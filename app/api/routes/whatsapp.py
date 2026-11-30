"""WhatsApp webhook endpoints."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.dialects.postgresql import insert
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.integrations.whatsapp.parser import ParsedEvent, build_events
from app.integrations.whatsapp.signature import (
    verify_signature,
    verify_webhook_token,
)
from app.models import WebhookEvent

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get(
    "/webhooks/whatsapp",
    summary="Meta webhook verification",
    response_class=PlainTextResponse,
)
def verify_webhook(request: Request) -> PlainTextResponse:
    settings = get_settings()
    params = request.query_params

    if params.get("hub.mode") != "subscribe":
        raise HTTPException(status_code=403, detail="Verification failed")

    if not verify_webhook_token(
        params.get("hub.verify_token"), settings.whatsapp_verify_secret
    ):
        logger.warning("whatsapp_verification_rejected")
        raise HTTPException(status_code=403, detail="Verification failed")

    return PlainTextResponse(params.get("hub.challenge") or "")


@router.post(
    "/webhooks/whatsapp",
    summary="Receive WhatsApp Cloud API events",
    status_code=200,
)
async def receive_webhook(request: Request) -> dict[str, str]:
    settings = get_settings()
    raw_body = await request.body()

    if settings.whatsapp_verify_signature:
        secret = settings.whatsapp_signing_secret
        if not secret:
            logger.error("whatsapp_signature_secret_missing")
            raise HTTPException(
                status_code=503, detail="Webhook verification is not configured"
            )
        if not verify_signature(
            raw_body, request.headers.get("X-Hub-Signature-256"), secret
        ):
            logger.warning("whatsapp_signature_rejected")
            raise HTTPException(status_code=401, detail="Invalid signature")

    try:
        payload = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON") from exc

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")

    events = build_events(payload)
    if events:
        await run_in_threadpool(_store_events, events)

    return {"status": "received"}


def _store_events(events: list[ParsedEvent]) -> None:
    now = datetime.now(UTC)
    values = [
        {
            "id": uuid.uuid4(),
            "dedupe_key": event.dedupe_key,
            "event_type": event.event_type,
            "payload": event.payload,
            "status": "pending",
            "attempts": 0,
            "next_attempt_at": now,
        }
        for event in events
    ]

    statement = (
        insert(WebhookEvent)
        .values(values)
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
    )

    with SessionLocal() as session:
        session.execute(statement)
        session.commit()
