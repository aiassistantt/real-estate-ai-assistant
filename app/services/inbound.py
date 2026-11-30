"""Dialogue processing: persist messages, call the AI, send the reply."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.integrations.ai.client import (
    AIClient,
    AIError,
    HistoryMessage,
    get_ai_client,
)
from app.integrations.whatsapp.client import (
    WhatsAppClient,
    WhatsAppError,
    get_whatsapp_client,
)
from app.integrations.whatsapp.parser import extract_text
from app.models import Contact, Conversation, Message, WebhookEvent

logger = logging.getLogger(__name__)

UNSUPPORTED_MESSAGE_REPLY = (
    "Please send your question as text so I can help. / "
    "Пожалуйста, отправьте вопрос текстом, чтобы я смог помочь."
)


def process_event(session: Session, event: WebhookEvent) -> None:
    if event.event_type == "inbound_message":
        _handle_inbound_message(session, event)
    elif event.event_type == "status_update":
        _handle_status_update(session, event)
    else:
        logger.warning(
            "unknown_event_type", extra={"event_type": event.event_type}
        )


def _handle_inbound_message(session: Session, event: WebhookEvent) -> None:
    data = event.payload or {}
    message = data.get("message") or {}
    sender = str(message.get("from") or "")
    wa_message_id = str(message.get("id") or "")
    msg_type = str(message.get("type") or "unknown")

    if not sender or not wa_message_id:
        return

    now = datetime.now(UTC)
    text = extract_text(message)
    contact_name = data.get("contact_name")

    contact = session.scalar(select(Contact).where(Contact.wa_id == sender))
    if contact is None:
        contact = Contact(wa_id=sender, profile_name=contact_name)
        session.add(contact)
        session.flush()
    elif contact_name and contact.profile_name != contact_name:
        contact.profile_name = contact_name

    conversation = session.scalar(
        select(Conversation).where(Conversation.contact_id == contact.id)
    )
    if conversation is None:
        conversation = Conversation(contact_id=contact.id, last_message_at=now)
        session.add(conversation)
        session.flush()
    conversation.last_message_at = now

    inbound = session.scalar(
        select(Message).where(Message.wa_message_id == wa_message_id)
    )
    if inbound is None:
        session.add(
            Message(
                conversation_id=conversation.id,
                direction="inbound",
                wa_message_id=wa_message_id,
                msg_type=msg_type,
                text=text,
                status="received",
                created_at=now,
            )
        )
    session.commit()

    reply_key = f"reply:{wa_message_id}"
    outbound = session.scalar(
        select(Message).where(Message.idempotency_key == reply_key)
    )
    if outbound is not None and outbound.status == "sent":
        logger.info(
            "reply_already_sent",
            extra={"conversation_id": str(conversation.id)},
        )
        return

    if outbound is None:
        reply = _generate_reply(session, conversation.id, text)
        outbound = Message(
            conversation_id=conversation.id,
            direction="outbound",
            idempotency_key=reply_key,
            msg_type="text",
            text=reply,
            status="pending",
            created_at=now,
        )
        session.add(outbound)
        session.commit()

    _deliver(session, conversation.id, sender, outbound)


def _generate_reply(
    session: Session, conversation_id: UUID, text: str | None
) -> str:
    if not text:
        return UNSUPPORTED_MESSAGE_REPLY

    history = _load_history(session, conversation_id)
    ai_client: AIClient = get_ai_client()
    try:
        return ai_client.generate_reply(history)
    except AIError:
        raise
    except Exception as exc:  # defensive: never leak provider payloads
        raise AIError(type(exc).__name__) from exc


def _deliver(
    session: Session,
    conversation_id: UUID,
    recipient: str,
    outbound: Message,
) -> None:
    client: WhatsAppClient = get_whatsapp_client()
    try:
        result = client.send_text(recipient, outbound.text or "")
    except WhatsAppError as exc:
        outbound.status = "failed"
        outbound.error_code = exc.code
        session.commit()
        logger.warning(
            "whatsapp_send_failed",
            extra={
                "conversation_id": str(conversation_id),
                "error_code": exc.code,
            },
        )
        if exc.retryable:
            raise
        return

    outbound.status = "sent"
    outbound.wa_message_id = result.wa_message_id
    conversation = session.get(Conversation, conversation_id)
    if conversation is not None:
        conversation.last_message_at = datetime.now(UTC)
    session.commit()
    logger.info(
        "reply_sent",
        extra={
            "conversation_id": str(conversation_id),
            "wa_message_id": result.wa_message_id,
        },
    )


def _load_history(
    session: Session, conversation_id: UUID
) -> list[HistoryMessage]:
    limit = get_settings().conversation_history_limit
    statement = (
        select(Message)
        .where(
            Message.conversation_id == conversation_id,
            Message.text.is_not(None),
            or_(
                Message.direction == "inbound",
                (Message.direction == "outbound") & (Message.status == "sent"),
            ),
        )
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(limit)
    )
    rows = list(session.scalars(statement).all())
    rows.reverse()

    return [
        HistoryMessage(
            role="user" if row.direction == "inbound" else "assistant",
            content=row.text or "",
        )
        for row in rows
    ]


def _handle_status_update(session: Session, event: WebhookEvent) -> None:
    status = (event.payload or {}).get("status") or {}
    wa_message_id = status.get("id")
    state = status.get("status")
    if not wa_message_id or not state:
        return

    message = session.scalar(
        select(Message).where(Message.wa_message_id == wa_message_id)
    )
    if message is None:
        return

    message.status = str(state)
    if state == "failed":
        errors = status.get("errors") or []
        code = errors[0].get("code") if errors else None
        message.error_code = str(code)[:64] if code is not None else "send_failed"
    session.commit()
