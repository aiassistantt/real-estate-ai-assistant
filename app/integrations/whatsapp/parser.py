"""Parse WhatsApp Cloud API webhook payloads into durable queue events."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SUPPORTED_TEXT_TYPES = {"text", "button", "interactive"}


@dataclass(frozen=True)
class ParsedEvent:
    dedupe_key: str
    event_type: str
    payload: dict[str, Any]


def extract_text(message: dict[str, Any]) -> str | None:
    """Return the user-visible text for simple message types."""
    msg_type = message.get("type")
    if msg_type == "text":
        body = (message.get("text") or {}).get("body")
        return body.strip() if isinstance(body, str) and body.strip() else None
    if msg_type == "button":
        body = (message.get("button") or {}).get("text")
        return body.strip() if isinstance(body, str) and body.strip() else None
    if msg_type == "interactive":
        interactive = message.get("interactive") or {}
        reply = interactive.get("button_reply") or interactive.get(
            "list_reply"
        )
        title = (reply or {}).get("title")
        return title.strip() if isinstance(title, str) and title.strip() else None
    return None


def _contact_name(
    contacts: list[dict[str, Any]], wa_id: str
) -> str | None:
    for contact in contacts:
        if contact.get("wa_id") == wa_id:
            name = (contact.get("profile") or {}).get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()[:255]
    return None


def build_events(payload: dict[str, Any]) -> list[ParsedEvent]:
    """Flatten a webhook payload into one queue event per message/status."""
    events: list[ParsedEvent] = []

    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            contacts = value.get("contacts") or []

            for message in value.get("messages") or []:
                message_id = message.get("id")
                sender = message.get("from")
                if not message_id or not sender:
                    continue
                events.append(
                    ParsedEvent(
                        dedupe_key=f"wa_msg:{message_id}",
                        event_type="inbound_message",
                        payload={
                            "message": message,
                            "contact_name": _contact_name(contacts, sender),
                        },
                    )
                )

            for status in value.get("statuses") or []:
                message_id = status.get("id")
                state = status.get("status")
                timestamp = status.get("timestamp")
                if not message_id or not state:
                    continue
                events.append(
                    ParsedEvent(
                        dedupe_key=(
                            f"wa_status:{message_id}:{state}:{timestamp}"
                        ),
                        event_type="status_update",
                        payload={"status": status},
                    )
                )

    return events
