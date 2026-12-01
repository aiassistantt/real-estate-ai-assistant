"""Structured logging with request correlation and secret redaction."""

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

from app.core.config import get_settings

REQUEST_ID_HEADER = "X-Request-ID"

_SENSITIVE_KEYS = {
    "access_token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "database_url",
    "password",
    "secret",
    "token",
}
_SENSITIVE_PATTERN = re.compile(
    r"(?i)\b(api[_-]?key|authorization|password|secret|token)\b\s*[:=]\s*\S+"
)
_SAFE_LOG_KEYS = {
    "event",
    "method",
    "path",
    "status_code",
    "duration_ms",
    "request_id",
    "service",
    "version",
    "environment",
    "client_ip",
    "error_code",
    "conversation_id",
    "wa_message_id",
    "event_id",
    "event_type",
}


def _redact_value(key: str, value: Any) -> Any:
    if key.lower() in _SENSITIVE_KEYS:
        return "***"
    if isinstance(value, str):
        return _SENSITIVE_PATTERN.sub(r"\1=***", value)
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": _SENSITIVE_PATTERN.sub(
                r"\1=***", record.getMessage()
            ),
        }

        for key, value in record.__dict__.items():
            if key in _SAFE_LOG_KEYS and key != "message":
                payload[key] = _redact_value(key, value)

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


class SensitiveDataFilter(logging.Filter):
    """Drops unstructured payloads and masks credentials in log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        for key in list(record.__dict__):
            if key.lower() in _SENSITIVE_KEYS:
                record.__dict__[key] = "***"
        return True


def configure_logging(level: str | None = None) -> None:
    settings = get_settings()
    log_level = (level or settings.log_level).upper()

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(SensitiveDataFilter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(log_level)

    for noisy_logger in ("uvicorn.access", "uvicorn.error"):
        logging.getLogger(noisy_logger).handlers.clear()
        logging.getLogger(noisy_logger).propagate = True
        logging.getLogger(noisy_logger).setLevel(log_level)

    # httpx logs full URLs at INFO; URLs may contain bot/API tokens.
    for noisy_logger in ("httpx", "httpcore"):
        logging.getLogger(noisy_logger).handlers.clear()
        logging.getLogger(noisy_logger).propagate = True
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)

    # Never log SQL statements or bound parameters: they contain PII.
    sqlalchemy_logger = logging.getLogger("sqlalchemy.engine")
    sqlalchemy_logger.handlers.clear()
    sqlalchemy_logger.propagate = True
    sqlalchemy_logger.setLevel(logging.WARNING)

    # Our middleware emits structured access logs; avoid duplicate plain lines.
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.propagate = False
    access_logger.disabled = True
