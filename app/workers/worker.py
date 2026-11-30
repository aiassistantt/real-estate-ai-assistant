"""Durable queue worker for inbound WhatsApp events."""

from __future__ import annotations

import logging
import signal
import time
from datetime import UTC, datetime, timedelta
from types import FrameType

from sqlalchemy import select

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import SessionLocal
from app.models import WebhookEvent
from app.services.inbound import process_event

logger = logging.getLogger(__name__)

_stopping = False


def _request_stop(signum: int, frame: FrameType | None) -> None:
    global _stopping
    _stopping = True


def claim_event(session) -> WebhookEvent | None:
    now = datetime.now(UTC)
    event = session.scalar(
        select(WebhookEvent)
        .where(
            WebhookEvent.status == "pending",
            WebhookEvent.next_attempt_at <= now,
        )
        .order_by(WebhookEvent.created_at)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if event is not None:
        event.status = "processing"
        session.commit()
    return event


def process_one() -> bool:
    settings = get_settings()

    with SessionLocal() as session:
        event = claim_event(session)
        if event is None:
            return False

        event_id = event.id
        try:
            process_event(session, event)
        except Exception as exc:
            session.rollback()
            failed = session.get(WebhookEvent, event_id)
            if failed is not None:
                failed.attempts += 1
                failed.last_error = type(exc).__name__[:255]
                retryable = getattr(exc, "retryable", True)
                if (
                    not retryable
                    or failed.attempts >= settings.worker_max_attempts
                ):
                    failed.status = "failed"
                else:
                    failed.status = "pending"
                    delay = min(300, 2**failed.attempts)
                    failed.next_attempt_at = datetime.now(UTC) + timedelta(
                        seconds=delay
                    )
                session.commit()
            logger.warning(
                "worker_event_failed",
                extra={
                    "event_id": str(event_id),
                    "error_code": type(exc).__name__,
                },
            )
            return True

        processed = session.get(WebhookEvent, event_id)
        if processed is not None:
            processed.status = "processed"
            processed.processed_at = datetime.now(UTC)
            session.commit()
        logger.info(
            "worker_event_processed", extra={"event_id": str(event_id)}
        )
        return True


def run() -> None:
    configure_logging()
    settings = get_settings()

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)

    logger.info(
        "worker_started",
        extra={
            "service": settings.app_name,
            "environment": settings.app_env,
        },
    )

    while not _stopping:
        handled = process_one()
        if not handled:
            time.sleep(settings.worker_poll_seconds)

    logger.info("worker_stopped", extra={"service": settings.app_name})


if __name__ == "__main__":
    run()
