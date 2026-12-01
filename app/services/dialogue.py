"""Qualification dialogue pipeline.

The LLM extracts values and writes grounded answers; this module owns slot
policy, scoring, handoff and persistence.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.guardrails import sanitize_reply
from app.domain.knowledge import search
from app.domain.qualification import (
    SLOT_ORDER,
    detect_language,
    evaluate,
    handoff_reason,
    is_question,
    merge_extracted,
    next_slot,
    question_for,
    slot_value,
)
from app.integrations.ai.client import AIError, HistoryMessage, get_ai_client
from app.integrations.ai.extraction import extract_slots
from app.models import Contact, Conversation, Handoff, Lead, LeadSlot, Message

logger = logging.getLogger(__name__)

REGINA_WHATSAPP_NUMBER = os.getenv("REGINA_WHATSAPP_NUMBER", "").strip()
KB_TOP_K = int(os.getenv("KB_TOP_K", "5"))

ALL_SLOTS = (*SLOT_ORDER, "financing")


@dataclass
class HandoffInfo:
    conversation_id: str
    lead_id: str
    reason_code: str
    card: str
    assigned_to: str | None


@dataclass
class ProcessResult:
    reply: str | None = None
    outbound_id: str | None = None
    handoff: HandoffInfo | None = None
    paused: bool = False
    temperature: str = "unqualified"


def _get_or_create_contact(
    session: Session, wa_id: str, profile_name: str | None
) -> Contact:
    contact = session.scalar(select(Contact).where(Contact.wa_id == wa_id))
    if contact is None:
        contact = Contact(wa_id=wa_id, profile_name=profile_name)
        session.add(contact)
        session.flush()
    elif profile_name and contact.profile_name != profile_name:
        contact.profile_name = profile_name
    return contact


def _get_or_create_conversation(
    session: Session, contact: Contact, now: datetime
) -> Conversation:
    conversation = session.scalar(
        select(Conversation).where(Conversation.contact_id == contact.id)
    )
    if conversation is None:
        conversation = Conversation(contact_id=contact.id, last_message_at=now)
        session.add(conversation)
        session.flush()
    conversation.last_message_at = now
    return conversation


def _get_or_create_lead(
    session: Session, contact: Contact, conversation: Conversation
) -> Lead:
    lead = session.scalar(
        select(Lead).where(Lead.conversation_id == conversation.id)
    )
    if lead is None:
        lead = Lead(contact_id=contact.id, conversation_id=conversation.id)
        session.add(lead)
        session.flush()
    return lead


def _load_slots(session: Session, lead: Lead) -> dict[str, dict[str, Any]]:
    rows = session.scalars(
        select(LeadSlot).where(LeadSlot.lead_id == lead.id)
    ).all()
    return {
        row.slot_key: {
            "value": row.value,
            "status": row.status,
            "asked_count": row.asked_count,
            "last_asked_at": row.last_asked_at,
        }
        for row in rows
    }


def _save_slots(
    session: Session,
    lead: Lead,
    slots: dict[str, dict[str, Any]],
    changed: list[str],
) -> None:
    for key in changed:
        item = slots[key]
        row = session.scalar(
            select(LeadSlot).where(
                LeadSlot.lead_id == lead.id, LeadSlot.slot_key == key
            )
        )
        if row is None:
            row = LeadSlot(lead_id=lead.id, slot_key=key)
            session.add(row)
        row.value = item.get("value")
        row.status = item.get("status", "answered")
        row.confidence = float(item.get("confidence") or 0.0)
    session.commit()


def _mark_asked(session: Session, lead: Lead, slot: str, now: datetime) -> None:
    row = session.scalar(
        select(LeadSlot).where(
            LeadSlot.lead_id == lead.id, LeadSlot.slot_key == slot
        )
    )
    if row is None:
        row = LeadSlot(lead_id=lead.id, slot_key=slot)
        session.add(row)
    row.status = "asked"
    row.asked_count = (row.asked_count or 0) + 1
    row.last_asked_at = now
    session.commit()


def _known_slots_for_prompt(slots: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        key: (item or {}).get("value")
        for key, item in slots.items()
        if (item or {}).get("status") == "answered" and (item or {}).get("value")
    }


def _format_kb(hits: list[dict[str, Any]]) -> str:
    parts = []
    for hit in hits:
        source = hit.get("source_url") or "agency knowledge"
        parts.append(f"- {hit.get('title')} ({source}): {hit.get('content')}")
    return "\n".join(parts)


def _handoff_card(
    contact: Contact,
    lead: Lead,
    slots: dict[str, dict[str, Any]],
    reason: str,
) -> str:
    def value(key: str) -> str:
        item = slot_value(slots, key)
        if isinstance(item, dict):
            return f"{item.get('min')}-{item.get('max')}"
        return str(item or "unknown")

    return (
        "Новая заявка для Regina\n"
        f"Клиент: {contact.wa_id}\n"
        f"Город: {value('city')}\n"
        f"Сделка: {value('deal_type')}\n"
        f"Тип: {value('property_type')}\n"
        f"Бюджет: {value('budget')} {value('currency')}\n"
        f"Срок: {value('timeline')}\n"
        f"Цель: {value('purpose')}\n"
        f"Температура: {lead.temperature} ({lead.score})\n"
        f"Причина: {reason}"
    )


def _handoff_reply(language: str) -> str:
    if language == "ru":
        return (
            "Передаю ваш запрос Регине — она свяжется с вами и уточнит детали. "
            "Спасибо!"
        )
    return (
        "I am passing your request to Regina. She will contact you to confirm "
        "the details. Thank you!"
    )


def _fallback_answer(language: str, has_question: bool, question: str | None) -> str:
    if has_question:
        base = (
            "У меня нет подтверждённой информации по этому вопросу — уточню у Регины."
            if language == "ru"
            else "I do not have verified information on that yet — I will check with Regina."
        )
    else:
        base = "Спасибо, записал." if language == "ru" else "Thanks, noted."
    if question:
        return f"{base}\n\n{question}"
    return base


def _grounded_answer(
    text: str, language: str, kb_context: str
) -> str | None:
    if not kb_context:
        return None
    prompt = (
        "Use ONLY the verified agency knowledge below to answer the client. "
        "Do not invent prices, availability, legal, tax, visa or mortgage facts. "
        "If the knowledge does not contain the answer, say honestly that you will "
        "check with Regina. Preserve the exact property type: do not upgrade a house to a villa or change any fact. Say the information comes from the knowledge base/source, not necessarily the agency's own listing. Keep the answer short (1-2 paragraphs).\n\n"
        f"KNOWLEDGE:\n{kb_context}\n\n"
        f"CLIENT MESSAGE:\n{text}\n\n"
        f"Answer in {'Russian' if language == 'ru' else 'English'}."
    )
    try:
        return get_ai_client().generate_reply(
            [HistoryMessage(role="user", content=prompt)]
        )
    except AIError as exc:
        logger.warning(
            "grounded_answer_failed", extra={"error_code": exc.code}
        )
        return None


def _create_outbound(
    session: Session,
    conversation: Conversation,
    message_id: str,
    reply: str,
    now: datetime,
) -> Message:
    key = f"reply:{message_id}"
    existing = session.scalar(
        select(Message).where(Message.idempotency_key == key)
    )
    if existing is not None:
        return existing
    outbound = Message(
        conversation_id=conversation.id,
        direction="outbound",
        idempotency_key=key,
        msg_type="text",
        text=reply,
        status="pending",
        created_at=now,
    )
    session.add(outbound)
    session.commit()
    return outbound


def process_inbound(
    session: Session,
    *,
    wa_id: str,
    message_id: str,
    text: str,
    profile_name: str | None,
) -> ProcessResult:
    now = datetime.now(UTC)
    contact = _get_or_create_contact(session, wa_id, profile_name)
    conversation = _get_or_create_conversation(session, contact, now)
    lead = _get_or_create_lead(session, contact, conversation)

    existing = session.scalar(
        select(Message).where(Message.wa_message_id == message_id)
    )
    if existing is not None:
        return ProcessResult()

    session.add(
        Message(
            conversation_id=conversation.id,
            direction="inbound",
            wa_message_id=message_id,
            msg_type="text",
            text=text,
            status="received",
            created_at=now,
        )
    )
    conversation.last_message_at = now
    session.commit()

    if not conversation.bot_enabled:
        logger.info(
            "bot_paused_inbound_stored",
            extra={"conversation_id": str(conversation.id)},
        )
        return ProcessResult(paused=True, temperature=lead.temperature)

    language = detect_language(text)
    slots = _load_slots(session, lead)
    extracted = extract_slots(text, _known_slots_for_prompt(slots), language)
    slots, changed = merge_extracted(slots, extracted)
    if changed:
        _save_slots(session, lead, slots, changed)

    signals = {
        "explicit_human_request": bool(extracted.get("explicit_human_request")),
        "viewing_within_7_days": bool(extracted.get("viewing_within_7_days")),
        "financing": slot_value(slots, "financing"),
        "has_contact": bool(contact.wa_id),
    }
    score = evaluate(slots, signals)

    lead.score = score.score
    lead.temperature = score.temperature
    lead.score_reasons = score.reasons
    lead.rule_version = score.rule_version
    lead.status = (
        "qualified"
        if all(slot_value(slots, key) for key in ("city", "deal_type", "budget", "currency", "timeline"))
        else "qualifying"
    )
    session.commit()

    reason = handoff_reason(score, signals)
    if reason is None and score.temperature == "hot":
        reason = "hot_lead"
    if reason:
        conversation.bot_enabled = False
        conversation.status = "handoff_pending"
        lead.status = "transferred"
        lead.transferred_at = now
        lead.owner_agent_id = REGINA_WHATSAPP_NUMBER or "regina"
        card = _handoff_card(contact, lead, slots, reason)
        pending = session.scalar(
            select(Handoff).where(
                Handoff.conversation_id == conversation.id,
                Handoff.status == "pending",
            )
        )
        if pending is None:
            session.add(
                Handoff(
                    conversation_id=conversation.id,
                    lead_id=lead.id,
                    reason_code=reason,
                    triggered_by_rule=reason,
                    status="pending",
                    assigned_to=REGINA_WHATSAPP_NUMBER or "regina",
                    notes=card,
                )
            )
        reply = sanitize_reply(_handoff_reply(language), language)
        outbound = _create_outbound(
            session, conversation, message_id, reply, now
        )
        session.commit()
        logger.info(
            "lead_handoff_created",
            extra={"conversation_id": str(conversation.id), "error_code": reason},
        )
        return ProcessResult(
            reply=reply,
            outbound_id=str(outbound.id),
            handoff=HandoffInfo(
                conversation_id=str(conversation.id),
                lead_id=str(lead.id),
                reason_code=reason,
                card=card,
                assigned_to=REGINA_WHATSAPP_NUMBER or "regina",
            ),
            temperature=lead.temperature,
        )

    next_key = next_slot(slots)
    question = question_for(next_key, language) if next_key else None
    kb_hits = search(session, text, KB_TOP_K) if is_question(text) else []
    kb_context = _format_kb(kb_hits)

    if is_question(text):
        answer = _grounded_answer(text, language, kb_context)
        if answer:
            reply = f"{answer.strip()}\n\n{question}" if question else answer.strip()
        else:
            reply = _fallback_answer(language, True, question)
    elif question:
        reply = question
    else:
        reply = (
            "Спасибо, все ключевые детали записал. Регина свяжется с вами."
            if language == "ru"
            else "Thanks, I have the key details. Regina will follow up with you."
        )

    reply = sanitize_reply(reply, language)

    if next_key:
        _mark_asked(session, lead, next_key, now)

    outbound = _create_outbound(session, conversation, message_id, reply, now)
    session.commit()
    logger.info(
        "dialogue_reply_created",
        extra={"conversation_id": str(conversation.id)},
    )
    return ProcessResult(
        reply=reply,
        outbound_id=str(outbound.id),
        temperature=lead.temperature,
    )
