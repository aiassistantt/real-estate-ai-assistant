"""Green-API demo bridge.

Green-API webhook -> qualification pipeline -> Green-API sendMessage.
The pipeline owns slots, scoring, handoff and knowledge retrieval.
"""

from __future__ import annotations

import logging
import os
from typing import Any
from uuid import UUID

import httpx
from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app.core.logging import configure_logging
from app.db.session import SessionLocal
from app.models import Message
from app.services.dialogue import process_inbound

configure_logging()
logger = logging.getLogger(__name__)

GREENAPI_API_URL = os.getenv(
    "GREENAPI_API_URL", "https://api.green-api.com"
).rstrip("/")
GREENAPI_ID_INSTANCE = os.getenv("GREENAPI_ID_INSTANCE", "")
GREENAPI_API_TOKEN = os.getenv("GREENAPI_API_TOKEN", "")
GREENAPI_WEBHOOK_SECRET = os.getenv("GREENAPI_WEBHOOK_SECRET", "")
REGINA_WHATSAPP_NUMBER = os.getenv("REGINA_WHATSAPP_NUMBER", "").strip()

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
        return response.json().get("idMessage")
    except ValueError:
        return None


def _handle_message(
    chat_id: str,
    wa_id: str,
    message_id: str,
    text: str,
    profile_name: str | None,
) -> None:
    with SessionLocal() as session:
        result = process_inbound(
            session,
            wa_id=wa_id,
            message_id=message_id,
            text=text,
            profile_name=profile_name,
        )

        if result.reply and result.outbound_id:
            try:
                greenapi_id = _send_greenapi_text(chat_id, result.reply)
            except httpx.HTTPError:
                greenapi_id = None
            outbound = session.get(Message, UUID(result.outbound_id))
            if outbound is not None:
                if greenapi_id:
                    outbound.status = "sent"
                    outbound.wa_message_id = str(greenapi_id)[:128]
                else:
                    outbound.status = "failed"
                    outbound.error_code = "greenapi_send_failed"
                session.commit()
            if greenapi_id:
                logger.info(
                    "greenapi_reply_sent",
                    extra={"conversation_id": result.handoff.conversation_id}
                    if result.handoff
                    else {},
                )

        if result.handoff and REGINA_WHATSAPP_NUMBER:
            if REGINA_WHATSAPP_NUMBER != wa_id:
                try:
                    _send_greenapi_text(
                        f"{REGINA_WHATSAPP_NUMBER}@c.us", result.handoff.card
                    )
                    logger.info(
                        "regina_handoff_notified",
                        extra={"conversation_id": result.handoff.conversation_id},
                    )
                except httpx.HTTPError:
                    logger.warning("regina_handoff_notify_failed")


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
    try:
        await run_in_threadpool(
            _handle_message,
            chat_id,
            wa_id,
            str(message_id),
            text,
            sender.get("senderName"),
        )
    except Exception as exc:  # defensive: never leak message contents
        logger.warning(
            "greenapi_pipeline_failed",
            extra={"error_code": type(exc).__name__},
        )
    return {"status": "ok"}
