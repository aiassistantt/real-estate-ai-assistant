"""Isolated Evolution API bridge for the demo WhatsApp channel.

This module is intentionally separate from the official Meta Cloud API
integration. It receives Evolution API webhooks, generates a reply with the
same AI provider, stores the dialogue in the existing database and sends the
answer back through Evolution API.

It is a demo-only component and must not be exposed to the public internet.
"""

from __future__ import annotations

import html
import logging
import os
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import or_, select
from starlette.concurrency import run_in_threadpool

from app.core.logging import configure_logging
from app.db.session import SessionLocal
from app.integrations.ai.client import (
    AIError,
    HistoryMessage,
    get_ai_client,
)
from app.models import Contact, Conversation, Message

configure_logging()
logger = logging.getLogger(__name__)

EVOLUTION_API_URL = os.getenv("EVOLUTION_API_URL", "http://evolution_api:8080").rstrip("/")
EVOLUTION_API_KEY = os.getenv("EVOLUTION_API_KEY", "")
EVOLUTION_INSTANCE = os.getenv("EVOLUTION_INSTANCE", "real-estate-demo")
EVOLUTION_WEBHOOK_SECRET = os.getenv("EVOLUTION_WEBHOOK_SECRET", "")
EVOLUTION_BRIDGE_URL = os.getenv(
    "EVOLUTION_BRIDGE_URL", "http://evolution-bridge:8000"
).rstrip("/")
HISTORY_LIMIT = int(os.getenv("CONVERSATION_HISTORY_LIMIT", "20"))

app = FastAPI(title="Evolution WhatsApp Demo Bridge", docs_url=None, redoc_url=None)


def _headers() -> dict[str, str]:
    return {"apikey": EVOLUTION_API_KEY, "Content-Type": "application/json"}


def _extract_text(message: Any) -> str | None:
    if not isinstance(message, dict):
        return None
    for key in ("conversation", "extendedTextMessage", "imageMessage", "videoMessage"):
        value = message.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            text = value.get("text") or value.get("caption")
            if isinstance(text, str) and text.strip():
                return text.strip()
    for key in (
        "buttonsResponseMessage",
        "listResponseMessage",
        "templateButtonReplyMessage",
    ):
        value = message.get(key)
        if isinstance(value, dict):
            text = (
                value.get("selectedDisplayText")
                or value.get("selectedButtonId")
                or value.get("title")
            )
            if isinstance(text, str) and text.strip():
                return text.strip()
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


def _send_evolution_text(recipient_jid: str, text: str) -> str | None:
    url = f"{EVOLUTION_API_URL}/message/sendText/{EVOLUTION_INSTANCE}"
    response = httpx.post(
        url,
        headers=_headers(),
        json={"number": recipient_jid, "text": text[:4096]},
        timeout=30,
    )
    if response.status_code >= 400:
        logger.warning(
            "evolution_send_failed",
            extra={"status_code": response.status_code},
        )
        return None
    try:
        data = response.json()
        return (data.get("key") or {}).get("id")
    except ValueError:
        return None


def _handle_message(
    wa_id: str,
    wa_message_id: str,
    text: str,
    profile_name: str | None,
) -> None:
    now = datetime.now(UTC)

    with SessionLocal() as session:
        existing = session.scalar(
            select(Message).where(Message.wa_message_id == wa_message_id)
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
                wa_message_id=wa_message_id,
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
                "evolution_ai_failed",
                extra={"conversation_id": str(conversation.id), "error_code": exc.code},
            )
            return

        reply_key = f"evo-reply:{wa_message_id}"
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

        remote_jid = f"{wa_id}@s.whatsapp.net"
        try:
            evolution_id = _send_evolution_text(remote_jid, reply)
        except httpx.HTTPError:
            evolution_id = None

        if evolution_id:
            outbound.status = "sent"
            outbound.wa_message_id = evolution_id[:128]
            conversation.last_message_at = datetime.now(UTC)
            session.commit()
            logger.info(
                "evolution_reply_sent",
                extra={"conversation_id": str(conversation.id)},
            )
        else:
            outbound.status = "failed"
            outbound.error_code = "evolution_send_failed"
            session.commit()
            logger.warning(
                "evolution_reply_failed",
                extra={"conversation_id": str(conversation.id)},
            )


def _ensure_instance() -> None:
    payload = {
        "instanceName": EVOLUTION_INSTANCE,
        "qrcode": True,
        "integration": "WHATSAPP-BAILEYS",
        "webhook": {
            "enabled": True,
            "url": f"{EVOLUTION_BRIDGE_URL}/webhook",
            "headers": {"X-Bridge-Secret": EVOLUTION_WEBHOOK_SECRET},
            "byEvents": False,
            "base64": False,
            "events": ["MESSAGES_UPSERT"],
        },
    }
    response = httpx.post(
        f"{EVOLUTION_API_URL}/instance/create",
        headers=_headers(),
        json=payload,
        timeout=30,
    )
    if response.status_code >= 400:
        # Already exists is expected on repeat visits.
        logger.info(
            "evolution_instance_create",
            extra={"status_code": response.status_code},
        )


def _connection_state() -> str | None:
    response = httpx.get(
        f"{EVOLUTION_API_URL}/instance/connectionState/{EVOLUTION_INSTANCE}",
        headers=_headers(),
        timeout=15,
    )
    if response.status_code >= 400:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    instance = data.get("instance") or {}
    return instance.get("state") or data.get("state")


def _get_qr() -> str | None:
    response = httpx.get(
        f"{EVOLUTION_API_URL}/instance/connect/{EVOLUTION_INSTANCE}",
        headers=_headers(),
        timeout=30,
    )
    if response.status_code >= 400:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    for value in (
        data.get("base64"),
        (data.get("qrcode") or {}).get("base64") if isinstance(data.get("qrcode"), dict) else None,
    ):
        if isinstance(value, str) and value:
            return value
    return None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/qr", response_class=HTMLResponse)
def qr_page() -> HTMLResponse:
    try:
        _ensure_instance()
        state = _connection_state()
        qr = None if state == "open" else _get_qr()
    except httpx.HTTPError:
        state = None
        qr = None

    if state == "open":
        body = "<h2>WhatsApp подключён</h2><p>Можно писать боту.</p>"
    elif qr:
        image = qr if qr.startswith("data:image") else f"data:image/png;base64,{qr}"
        body = (
            "<h2>Сканируйте QR</h2>"
            "<p>WhatsApp → Связанные устройства → Связать устройство.</p>"
            f'<img alt="QR" src="{html.escape(image, quote=True)}" '
            'style="width:320px;height:320px;image-rendering:pixelated">'
            '<p>Страница обновляется каждые 15 секунд.</p>'
            '<meta http-equiv="refresh" content="15">'
        )
    else:
        body = (
            "<h2>QR пока недоступен</h2>"
            "<p>Проверьте, что Evolution API запущен, и обновите страницу.</p>"
            '<meta http-equiv="refresh" content="10">'
        )

    return HTMLResponse(
        "<!doctype html><html lang='ru'><head><meta charset='utf-8'>"
        "<title>WhatsApp Demo</title></head><body style='font-family:sans-serif;"
        "max-width:720px;margin:40px auto;padding:0 16px'>"
        f"{body}</body></html>"
    )


@app.post("/webhook")
async def evolution_webhook(
    request: Request,
    x_bridge_secret: str | None = Header(default=None),
) -> dict[str, str]:
    if EVOLUTION_WEBHOOK_SECRET and x_bridge_secret != EVOLUTION_WEBHOOK_SECRET:
        raise HTTPException(status_code=403, detail="Forbidden")

    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON") from exc

    event = str(payload.get("event") or "").lower()
    if event and event not in ("messages.upsert", "messages_upsert"):
        return {"status": "ignored"}

    data = payload.get("data")
    items = data if isinstance(data, list) else [data]

    for item in items:
        if not isinstance(item, dict):
            continue
        key = item.get("key") or {}
        if key.get("fromMe"):
            continue
        remote_jid = key.get("remoteJid") or ""
        if not isinstance(remote_jid, str) or not remote_jid.endswith(
            "@s.whatsapp.net"
        ):
            continue
        wa_id = remote_jid.split("@", 1)[0]
        wa_message_id = key.get("id")
        if not wa_id or not wa_message_id:
            continue
        text = _extract_text(item.get("message"))
        if not text:
            continue
        await run_in_threadpool(
            _handle_message,
            wa_id,
            str(wa_message_id),
            text,
            item.get("pushName"),
        )

    return {"status": "ok"}
