"""Telegram demo channel.

Long polling, no public webhook. Every text message goes through the same
qualification pipeline as the WhatsApp bridges: slots, scoring, handoff and KB.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import time
from collections import deque
from dataclasses import dataclass
from types import FrameType
from typing import Any
from uuid import UUID

import httpx

from app.core.logging import configure_logging
from app.db.session import SessionLocal
from app.models import Message
from app.services.dialogue import process_inbound

logger = logging.getLogger(__name__)

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
REGINA_TELEGRAM_CHAT_ID = os.getenv("REGINA_TELEGRAM_CHAT_ID", "").strip()
TELEGRAM_API_BASE = "https://api.telegram.org"

WELCOME_RU = (
    "Здравствуйте! Я AI-ассистент Регины по недвижимости "
    "в Дубае и Кейптауне."
)
WELCOME_EN = (
    "Hello! I am Regina's AI real estate assistant for Dubai and Cape Town."
)
HELP_RU = (
    "Я AI-ассистент Регины, не человек и не Регина. Помогаю с арендой и покупкой "
    "недвижимости в Дубае и Кейптауне. Соберу город, тип сделки, объект, бюджет, "
    "срок и цель. Если нужен человек — передам запрос Регине."
)
HELP_EN = (
    "I am Regina's AI assistant, not a human and not Regina. I help with renting "
    "and buying property in Dubai and Cape Town. I will collect the city, deal "
    "type, property type, budget, timeline and purpose. If you need a human, I "
    "will pass the request to Regina."
)
MAX_INPUT_CHARS = 4000
RATE_LIMIT_MAX = 10
RATE_LIMIT_WINDOW_SECONDS = 60

_recent_messages: dict[int, deque[float]] = {}

_stopping = False


@dataclass(frozen=True)
class TelegramMessage:
    chat_id: int
    message_id: int
    text: str
    profile_name: str | None
    language_code: str | None


def extract_message(update: dict[str, Any]) -> TelegramMessage | None:
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    if chat.get("type") != "private":
        return None
    from_user = message.get("from") or {}
    if from_user.get("is_bot"):
        return None
    text = message.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    chat_id = chat.get("id")
    message_id = message.get("message_id")
    if not isinstance(chat_id, int) or not isinstance(message_id, int):
        return None
    name = " ".join(
        part
        for part in (from_user.get("first_name"), from_user.get("last_name"))
        if part
    ) or from_user.get("username")
    return TelegramMessage(
        chat_id=chat_id,
        message_id=message_id,
        text=text.strip(),
        profile_name=name,
        language_code=from_user.get("language_code"),
    )


def _rate_limited(chat_id: int) -> bool:
    now = time.monotonic()
    queue = _recent_messages.setdefault(chat_id, deque())
    while queue and now - queue[0] > RATE_LIMIT_WINDOW_SECONDS:
        queue.popleft()
    if len(queue) >= RATE_LIMIT_MAX:
        return True
    queue.append(now)
    return False


def _send(client: httpx.Client, chat_id: int, text: str) -> int | None:
    try:
        response = client.post(
            "/sendMessage",
            json={"chat_id": chat_id, "text": text[:4096]},
        )
    except httpx.HTTPError as exc:
        logger.warning(
            "telegram_send_failed", extra={"error_code": type(exc).__name__}
        )
        return None
    if response.status_code != 200:
        logger.warning(
            "telegram_send_rejected", extra={"status_code": response.status_code}
        )
        return None
    try:
        return (response.json().get("result") or {}).get("message_id")
    except ValueError:
        return None


def _handle_update(client: httpx.Client, update: dict[str, Any]) -> None:
    message = extract_message(update)
    if message is None:
        return

    text = message.text[:MAX_INPUT_CHARS]
    language = "ru" if (message.language_code or "").startswith("ru") else "en"

    if text.strip() == "/help":
        _send(client, message.chat_id, HELP_RU if language == "ru" else HELP_EN)
        return

    if _rate_limited(message.chat_id):
        logger.warning("telegram_rate_limited")
        return

    is_start = text.startswith("/start")
    effective_text = (
        ("Здравствуйте" if language == "ru" else "Hello")
        if is_start
        else text
    )

    with SessionLocal() as session:
        result = process_inbound(
            session,
            wa_id=f"tg:{message.chat_id}",
            message_id=f"tg:{message.chat_id}:{message.message_id}",
            text=effective_text,
            profile_name=message.profile_name,
        )

        if result.reply and result.outbound_id:
            reply = result.reply
            if is_start:
                reply = f"{WELCOME_RU if language == 'ru' else WELCOME_EN}\n\n{reply}"
            telegram_message_id = _send(client, message.chat_id, reply)
            outbound = session.get(Message, UUID(result.outbound_id))
            if outbound is not None:
                outbound.text = reply
                if telegram_message_id:
                    outbound.status = "sent"
                    outbound.wa_message_id = (
                        f"tg-out:{message.chat_id}:{telegram_message_id}"[:128]
                    )
                else:
                    outbound.status = "failed"
                    outbound.error_code = "telegram_send_failed"
                session.commit()
            if telegram_message_id:
                logger.info(
                    "telegram_reply_sent",
                    extra={"conversation_id": result.handoff.conversation_id}
                    if result.handoff
                    else {},
                )

        if result.handoff and REGINA_TELEGRAM_CHAT_ID:
            try:
                regina_chat_id = int(REGINA_TELEGRAM_CHAT_ID)
            except ValueError:
                logger.warning("telegram_regina_chat_id_invalid")
            else:
                _send(client, regina_chat_id, result.handoff.card)
                logger.info(
                    "telegram_regina_notified",
                    extra={"conversation_id": result.handoff.conversation_id},
                )


def _request_stop(signum: int, frame: FrameType | None) -> None:
    global _stopping
    _stopping = True


def run() -> None:
    configure_logging()
    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)

    if not TELEGRAM_BOT_TOKEN:
        logger.warning("telegram_token_missing")
        while not _stopping:
            time.sleep(60)
        return

    logger.info("telegram_bot_started")
    offset = 0
    with httpx.Client(
        base_url=f"{TELEGRAM_API_BASE}/bot{TELEGRAM_BOT_TOKEN}",
        timeout=httpx.Timeout(40, connect=10),
    ) as client:
        try:
            client.post("/deleteWebhook", json={"drop_pending_updates": False})
        except httpx.HTTPError:
            logger.warning("telegram_delete_webhook_failed")

        while not _stopping:
            try:
                response = client.get(
                    "/getUpdates",
                    params={
                        "offset": offset,
                        "timeout": 30,
                        "allowed_updates": json.dumps(["message"]),
                    },
                )
                if response.status_code == 401:
                    logger.warning("telegram_unauthorized")
                    time.sleep(60)
                    continue
                if response.status_code == 409:
                    logger.warning("telegram_conflict")
                    time.sleep(10)
                    continue
                if response.status_code != 200:
                    logger.warning(
                        "telegram_poll_failed",
                        extra={"status_code": response.status_code},
                    )
                    time.sleep(5)
                    continue

                updates = response.json().get("result") or []
                for update in updates:
                    update_id = update.get("update_id")
                    if isinstance(update_id, int):
                        offset = update_id + 1
                    try:
                        _handle_update(client, update)
                    except Exception as exc:  # keep polling on one bad update
                        logger.warning(
                            "telegram_update_failed",
                            extra={"error_code": type(exc).__name__},
                        )
            except httpx.HTTPError as exc:
                logger.warning(
                    "telegram_network_error",
                    extra={"error_code": type(exc).__name__},
                )
                time.sleep(5)
            except Exception as exc:
                logger.warning(
                    "telegram_loop_error",
                    extra={"error_code": type(exc).__name__},
                )
                time.sleep(5)

    logger.info("telegram_bot_stopped")


if __name__ == "__main__":
    run()
