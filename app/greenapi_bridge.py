"""Green-API demo bridge.

Receives Green-API webhooks, generates a reply with the shared AI provider,
stores the dialogue in the existing database and sends the answer back through
Green-API.

This is an unofficial WhatsApp Web gateway, intended for the demo only.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import or_, select
from starlette.concurrency import run_in_threadpool

from app.core.logging import configure_logging
from app.db.session import SessionLocal
from app.integrations.ai.client import AIError, HistoryMessage, get_ai_client
from app.models import Contact, Conversation, Message

configure_logging()
logger = logging.getLogger(__name__)

GREENAPI_API_URL = os.getenv(
    "GREENAPI_API_URL", "https://api.green-api.com"
).rstrip("/")
GREENAPI_ID_INSTANCE = os.getenv("GREENAPI_ID_INSTANCE", "")
GREENAPI_API_TOKEN = os.getenv("GREENAPI_API_TOKEN", "")
GREENAPI_WEBHOOK_SECRET = os.getenv("GREENAPI_WEBHOOK_SECRET", "")
HISTORY_LIMIT = int(os.getenv("CONVERSATION_HISTORY_LIMIT", "20"))

app = FastAPI(title="Green-API WhatsApp Demo Bridge", docs_url=None, redoc_url=None)


def _extract_text(message_data: Any) -> str | None:
    if not isinstance(message_data, dict):
        return None
    msg_type = message_data.get("typeMessage")
    if msg_type == "textMessage":
        text = (message_data.get("textMessageData") or {}).get("textMessage")
        return text.strip() if isinstance(text, str) and text.strip() else None
    if msg_type == "extendedTextMessage":
        text = (message_data.get("extendedTextMessageData") or {}).get("text")
        return text.strip() if isinstance(text, str) and text.strip() else None
    if msg_type == "imageMessage":
        caption = (message_data.get("imageMessageData") or {}).get("caption")
        return caption.strip() if isinstance(caption, str) and caption.strip() else None
    return None


def _load_history(session, conversation_id) -> list[HistoryMessage]:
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
        .limit(HISTORY_LIMIT)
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


def _send_greenapi_text(chat_id: str, text: str) -> str | None:
    url = (
        f"{GREENAPI_API_URL}/waInstance{GREENAPI_ID_INSTANCE}/"
        f"sendMessage/{GREENAPI_API_TOKEN}"
    )
    response = httpx.post(
        url,
        json={"chatId": chat_id, "message": text[:20000]},
        timeout=30,
    )
    if response.status_code >= 400:
        logger.warning(
            "greenapi_send_failed",
            extra={"status_code": response.status_code},
        )
        return None
    try:
        data = response.json()
        return data.get("idMessage")
    except ValueError:
        return None


def _handle_message(
    chat_id: str,
    wa_id: str,
    message_id: str,
    text: str,
    profile_name: str | None,
) -> None:
    now = datetime.now(UTC)

    with SessionLocal() as session:
        existing = session.scalar(
            select(Message).where(Message.wa_message_id == message_id)
        )
        if existing is not None:
            return

        contact = session.scalar(select(Contact).where(Contact.wa_id == wa_id))
        if contact is None:
            contact = Contact(wa_id=wa_id, profile_name=profile_name)
            session.add(contact)
            session.flush()
        elif profile_name and contact.profile_name != profile_name:
            contact.profile_name = profile_name

        conversation = session.scalar(
            select(Conversation).where(Conversation.contact_id == contact.id)
        )
        if conversation is None:
            conversation = Conversation(contact_id=contact.id, last_message_at=now)
            session.add(conversation)
            session.flush()
        conversation.last_message_at = now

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
        session.commit()

        history = _load_history(session, conversation.id)
        try:
            reply = get_ai_client().generate_reply(history)
        except AIError as exc:
            logger.warning(
                "greenapi_ai_failed",
                extra={"conversation_id": str(conversation.id), "error_code": exc.code},
            )
            return

        reply_key = f"greenapi-reply:{message_id}"
        outbound = session.scalar(
            select(Message).where(Message.idempotency_key == reply_key)
        )
        if outbound is not None and outbound.status == "sent":
            return
        if outbound is None:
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

        try:
            greenapi_id = _send_greenapi_text(chat_id, reply)
        except httpx.HTTPError:
            greenapi_id = None

        if greenapi_id:
            outbound.status = "sent"
            outbound.wa_message_id = str(greenapi_id)[:128]
            conversation.last_message_at = datetime.now(UTC)
            session.commit()
            logger.info(
                "greenapi_reply_sent",
                extra={"conversation_id": str(conversation.id)},
            )
        else:
            outbound.status = "failed"
            outbound.error_code = "greenapi_send_failed"
            session.commit()
            logger.warning(
                "greenapi_reply_failed",
                extra={"conversation_id": str(conversation.id)},
            )


@app.get("/greenapi/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/greenapi/webhook/{secret}")
async def greenapi_webhook(secret: str, request: Request) -> dict[str, str]:
    if not GREENAPI_WEBHOOK_SECRET or secret != GREENAPI_WEBHOOK_SECRET:
        raise HTTPException(status_code=403, detail="Forbidden")

    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON") from exc

    if payload.get("typeWebhook") != "incomingMessageReceived":
        return {"status": "ignored"}

    sender = payload.get("senderData") or {}
    chat_id = sender.get("chatId") or ""
    message_id = payload.get("idMessage")
    if not isinstance(chat_id, str) or not chat_id.endswith("@c.us"):
        return {"status": "ignored"}
    if not message_id:
        return {"status": "ignored"}

    text = _extract_text(payload.get("messageData"))
    if not text:
        return {"status": "ignored"}

    wa_id = chat_id.split("@", 1)[0]
    await run_in_threadpool(
        _handle_message,
        chat_id,
        wa_id,
        str(message_id),
        text,
        sender.get("senderName"),
    )
    return {"status": "ok"}
