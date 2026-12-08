"""Telegram demo channel.

Long polling, no public webhook. Every text message goes through the same
qualification pipeline as the WhatsApp bridges: slots, scoring, handoff and KB.
"""

from __future__ import annotations

import json
import logging
import os
import re
import signal
import time
from collections import deque
from dataclasses import dataclass
from types import FrameType
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select

from app.core.logging import configure_logging
from app.domain.capabilities import (
    AGENT_HELP_EN,
    AGENT_HELP_RU,
    AGENT_SEARCHING_EN,
    AGENT_SEARCHING_RU,
    CAPABILITIES_EN as HELP_EN,
    CAPABILITIES_RU as HELP_RU,
)
from app.db.session import SessionLocal
from app.models import Contact, Conversation, Message
from app.services.agent_search import (
    format_listing_caption,
    get_last_results,
    load_more_agent_results,
    process_agent_message,
    reset_agent_session,
)
from app.services.dialogue import process_inbound

logger = logging.getLogger(__name__)

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
REGINA_TELEGRAM_CHAT_ID = os.getenv("REGINA_TELEGRAM_CHAT_ID", "").strip()
AGENT_IDS = {
    int(part)
    for part in os.getenv("TELEGRAM_AGENT_USER_IDS", "").split(",")
    if part.strip().isdigit()
}
AGENT_FOR_ALL = os.getenv("TELEGRAM_AGENT_FOR_ALL", "true").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
KEEP_ACTIVE_ON_HANDOFF = os.getenv(
    "TELEGRAM_HANDOFF_KEEP_ACTIVE", "true"
).strip().lower() not in ("0", "false", "no", "off")
TELEGRAM_API_BASE = "https://api.telegram.org"

WELCOME_RU = (
    "Здравствуйте! Я AI-ассистент Регины по недвижимости "
    "в Дубае и Кейптауне."
)
WELCOME_EN = (
    "Hello! I am Regina's AI real estate assistant for Dubai and Cape Town."
)
MAX_INPUT_CHARS = 4000
RATE_LIMIT_MAX = 10
RATE_LIMIT_WINDOW_SECONDS = 60
_ORDINALS = {
    "перв": 1,
    "втор": 2,
    "трет": 3,
    "четверт": 4,
    "пят": 5,
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
}

_recent_messages: dict[int, deque[float]] = {}

_stopping = False


@dataclass(frozen=True)
class TelegramMessage:
    chat_id: int
    message_id: int
    text: str
    profile_name: str | None
    language_code: str | None


@dataclass(frozen=True)
class TelegramCallback:
    callback_id: str
    chat_id: int
    data: str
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


def extract_callback(update: dict[str, Any]) -> TelegramCallback | None:
    callback = update.get("callback_query") or {}
    message = callback.get("message") or {}
    chat = message.get("chat") or {}
    if chat.get("type") != "private":
        return None
    chat_id = chat.get("id")
    callback_id = callback.get("id")
    data = callback.get("data")
    if not isinstance(chat_id, int) or not isinstance(callback_id, str):
        return None
    if not isinstance(data, str):
        return None
    from_user = callback.get("from") or {}
    return TelegramCallback(
        callback_id=callback_id,
        chat_id=chat_id,
        data=data,
        language_code=from_user.get("language_code"),
    )


def _agent_enabled(chat_id: int) -> bool:
    return AGENT_FOR_ALL or chat_id in AGENT_IDS


def _rate_limited(chat_id: int) -> bool:
    now = time.monotonic()
    queue = _recent_messages.setdefault(chat_id, deque())
    while queue and now - queue[0] > RATE_LIMIT_WINDOW_SECONDS:
        queue.popleft()
    if len(queue) >= RATE_LIMIT_MAX:
        return True
    queue.append(now)
    return False


def _typing(client: httpx.Client, chat_id: int) -> None:
    try:
        client.post(
            "/sendChatAction",
            json={"chat_id": chat_id, "action": "typing"},
        )
    except httpx.HTTPError:
        pass


def _send(
    client: httpx.Client,
    chat_id: int,
    text: str,
    reply_markup: dict[str, Any] | None = None,
) -> int | None:
    payload: dict[str, Any] = {"chat_id": chat_id, "text": text[:4096]}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        response = client.post(
            "/sendMessage",
            json=payload,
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



def _photo_keyboard(
    count: int, search_id: str | None = None, language: str = "ru"
) -> dict[str, Any] | None:
    if count <= 0:
        return None
    prefix = f"photo:{search_id}:" if search_id else "photo:"
    label = "Фото" if language == "ru" else "Photo"
    buttons = [
        {"text": f"{label} {index}", "callback_data": f"{prefix}{index}"}
        for index in range(1, count + 1)
    ]
    rows = [buttons[index : index + 3] for index in range(0, len(buttons), 3)]
    return {"inline_keyboard": rows}



def _results_keyboard(page: Any, language: str) -> dict[str, Any] | None:
    rows: list[list[dict[str, str]]] = []
    photo_buttons: list[dict[str, str]] = []
    label = "Фото" if language == "ru" else "Photo"
    search_id = getattr(page, "search_id", None)
    for offset, _item in enumerate(getattr(page, "items", []) or []):
        index = int(getattr(page, "start", 0)) + offset + 1
        callback = f"photo:{search_id}:{index}" if search_id else f"photo:{index}"
        photo_buttons.append({"text": f"{label} {index}", "callback_data": callback})
    for start in range(0, len(photo_buttons), 3):
        rows.append(photo_buttons[start : start + 3])
    if getattr(page, "has_more", False) and search_id:
        rows.append(
            [
                {
                    "text": "Ещё варианты" if language == "ru" else "More options",
                    "callback_data": f"more:{search_id}",
                }
            ]
        )
    return {"inline_keyboard": rows} if rows else None

def _answer_callback(
    client: httpx.Client, callback_id: str, text: str | None = None
) -> None:
    payload: dict[str, Any] = {"callback_query_id": callback_id}
    if text:
        payload["text"] = text
    try:
        client.post("/answerCallbackQuery", json=payload)
    except httpx.HTTPError:
        pass



def _photo_urls(item: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    for value in [item.get("image_url"), *(item.get("image_urls") or [])]:
        if not isinstance(value, str) or not value.startswith(("http://", "https://")):
            continue
        lowered = value.lower()
        if any(
            marker in lowered
            for marker in ("blank.gif", "spacer", "placeholder")
        ):
            continue
        if value not in urls:
            urls.append(value)
    return urls


def _download_photo(url: str) -> tuple[bytes, str] | None:
    referer = (
        "https://www.property24.com/"
        if "prop24" in url or "property24" in url
        else "https://www.propertyfinder.ae/"
    )
    try:
        response = httpx.get(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
                ),
                "Referer": referer,
            },
            timeout=20,
            follow_redirects=True,
        )
    except httpx.HTTPError as exc:
        logger.warning(
            "telegram_photo_download_failed",
            extra={"error_code": type(exc).__name__},
        )
        return None
    content_type = response.headers.get("content-type", "").split(";")[0].strip()
    if (
        response.status_code != 200
        or not content_type.startswith("image/")
        or len(response.content) < 1024
        or len(response.content) > 10 * 1024 * 1024
    ):
        return None
    return response.content, content_type

def _send_photo(
    client: httpx.Client, chat_id: int, item: dict[str, Any], language: str
) -> None:
    caption = format_listing_caption(item, language)
    source_url = item.get("source_url")
    reply_markup = None
    if isinstance(source_url, str) and source_url.startswith(("http://", "https://")):
        reply_markup = {
            "inline_keyboard": [
                [{"text": "Открыть объявление", "url": source_url}]
            ]
        }
    image_urls = _photo_urls(item)
    for image_url in image_urls[:3]:
        downloaded = _download_photo(image_url)
        if downloaded is None:
            continue
        content, content_type = downloaded
        data: dict[str, Any] = {
            "chat_id": str(chat_id),
            "caption": caption[:1024],
        }
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup)
        try:
            response = client.post(
                "/sendPhoto",
                data=data,
                files={"photo": ("photo.jpg", content, content_type)},
            )
            if response.status_code == 200:
                return
            logger.warning(
                "telegram_photo_upload_rejected",
                extra={"status_code": response.status_code},
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "telegram_photo_upload_failed",
                extra={"error_code": type(exc).__name__},
            )

    for image_url in image_urls[:1]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "photo": image_url,
            "caption": caption[:1024],
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        try:
            response = client.post("/sendPhoto", json=payload)
            if response.status_code == 200:
                return
            logger.warning(
                "telegram_photo_rejected",
                extra={"status_code": response.status_code},
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "telegram_photo_failed",
                extra={"error_code": type(exc).__name__},
            )
    _send(client, chat_id, caption, reply_markup=reply_markup)


def _send_photo_by_index(
    client: httpx.Client,
    chat_id: int,
    index: int,
    language: str,
    search_id: str | None = None,
) -> None:
    with SessionLocal() as session:
        items = get_last_results(session, f"tg:{chat_id}")
    if search_id and items and items[0].get("_search_id") != search_id:
        _send(
            client,
            chat_id,
            "Это старый список. Найдите варианты заново."
            if language == "ru"
            else "That list is old. Please search again.",
        )
        return
    if not items:
        _send(
            client,
            chat_id,
            "Сначала найдите варианты, потом попросите фото."
            if language == "ru"
            else "Find some options first, then ask for a photo.",
        )
        return
    if not 1 <= index <= len(items):
        _send(
            client,
            chat_id,
            f"Есть варианты 1–{len(items)}. Напишите, например: фото 2."
            if language == "ru"
            else f"There are options 1–{len(items)}. Try: photo 2.",
        )
        return
    _send_photo(client, chat_id, items[index - 1], language)


def _handle_callback(client: httpx.Client, update: dict[str, Any]) -> None:
    callback = extract_callback(update)
    if callback is None:
        return
    language = "ru" if (callback.language_code or "").startswith("ru") else "en"
    _answer_callback(client, callback.callback_id)
    if not _agent_enabled(callback.chat_id):
        return
    if callback.data.startswith("more:"):
        search_id = callback.data.split(":", 1)[1]
        with SessionLocal() as session:
            current = get_last_results(session, f"tg:{callback.chat_id}")
            if not current or current[0].get("_search_id") != search_id:
                _send(
                    client,
                    callback.chat_id,
                    "Это старый список. Найдите варианты заново."
                    if language == "ru"
                    else "That list is old. Please search again.",
                )
                return
            page = load_more_agent_results(
                session,
                chat_id=f"tg:{callback.chat_id}",
                language=language,
            )
        _send(
            client,
            callback.chat_id,
            page.text,
            _results_keyboard(page, language),
        )
        return

    match = re.fullmatch(r"photo:([0-9a-f]+):(\d+)", callback.data)
    if not match:
        return
    _send_photo_by_index(
        client,
        callback.chat_id,
        int(match.group(2)),
        language,
        match.group(1),
    )

def _handle_update(client: httpx.Client, update: dict[str, Any]) -> None:
    message = extract_message(update)
    if message is None:
        return

    text = message.text[:MAX_INPUT_CHARS]
    language = "ru" if (message.language_code or "").startswith("ru") else "en"
    is_agent = _agent_enabled(message.chat_id)

    if is_agent and text.strip() in ("/start", "/help"):
        _send(client, message.chat_id, AGENT_HELP_RU if language == "ru" else AGENT_HELP_EN)
        return
    if is_agent and text.strip() == "/reset":
        try:
            with SessionLocal() as session:
                reset_agent_session(session, f"tg:{message.chat_id}")
        except Exception as exc:
            logger.warning("telegram_agent_reset_failed", extra={"error_code": type(exc).__name__})
        _send(
            client,
            message.chat_id,
            "Память очищена. Можно начинать новый поиск."
            if language == "ru"
            else "Memory cleared. You can start a new search.",
        )
        return
    if text.strip() == "/help":
        _send(client, message.chat_id, HELP_RU if language == "ru" else HELP_EN)
        return

    if is_agent and re.fullmatch(
        r"\s*(?:ещё|еще|дальше|more|next)\s*", text, re.I
    ):
        with SessionLocal() as session:
            page = load_more_agent_results(
                session,
                chat_id=f"tg:{message.chat_id}",
                language=language,
            )
        _send(client, message.chat_id, page.text, _results_keyboard(page, language))
        return

    if is_agent and re.search(r"(?:фото|photo)", text, re.I):
        match = re.search(r"(?:фото|photo)\s*(\d+)", text, re.I)
        if match:
            _send_photo_by_index(
                client, message.chat_id, int(match.group(1)), language
            )
            return
        lower = text.lower()
        for marker, index in _ORDINALS.items():
            if marker in lower:
                _send_photo_by_index(client, message.chat_id, index, language)
                return
        with SessionLocal() as session:
            last_results = get_last_results(session, f"tg:{message.chat_id}")
        if len(last_results) == 1:
            _send_photo_by_index(client, message.chat_id, 1, language)
            return
        if last_results:
            _send(
                client,
                message.chat_id,
                f"Какой вариант показать? Напишите, например: фото 2. "
                f"Всего вариантов: {len(last_results)}."
                if language == "ru"
                else f"Which option should I show? Try: photo 2. "
                f"Total options: {len(last_results)}.",
            )
            return
        _send(
            client,
            message.chat_id,
            "Сначала найдите варианты, потом попросите фото."
            if language == "ru"
            else "Find some options first, then ask for a photo.",
        )
        return

    if _rate_limited(message.chat_id):
        logger.warning("telegram_rate_limited")
        return

    if is_agent:
        _typing(client, message.chat_id)
        _send(
            client,
            message.chat_id,
            AGENT_SEARCHING_RU if language == "ru" else AGENT_SEARCHING_EN,
        )
        try:
            with SessionLocal() as session:
                page = process_agent_message(
                    session,
                    chat_id=f"tg:{message.chat_id}",
                    text=text,
                    language=language,
                )
        except Exception as exc:
            logger.warning(
                "telegram_agent_failed",
                extra={"error_code": type(exc).__name__},
            )
            _send(
                client,
                message.chat_id,
                "Поиск не получился. Попробуйте ещё раз."
                if language == "ru"
                else "The search failed. Please try again.",
            )
            return
        _typing(client, message.chat_id)
        _send(
            client,
            message.chat_id,
            page.text,
            _results_keyboard(page, language),
        )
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
            keep_active_on_handoff=KEEP_ACTIVE_ON_HANDOFF,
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



def _resume_paused_telegram_conversations() -> None:
    try:
        with SessionLocal() as session:
            conversations = session.scalars(
                select(Conversation)
                .join(Contact, Contact.id == Conversation.contact_id)
                .where(
                    Contact.wa_id.like("tg:%"),
                    Conversation.bot_enabled.is_(False),
                )
            ).all()
            for conversation in conversations:
                conversation.bot_enabled = True
                conversation.status = "active"
            if conversations:
                session.commit()
                logger.info(
                    "telegram_paused_conversations_resumed",
                    extra={"count": len(conversations)},
                )
    except Exception as exc:
        logger.warning(
            "telegram_resume_paused_failed",
            extra={"error_code": type(exc).__name__},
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

    _resume_paused_telegram_conversations()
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
                        "allowed_updates": json.dumps(["message", "callback_query"]),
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
                        if update.get("callback_query"):
                            _handle_callback(client, update)
                        else:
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
