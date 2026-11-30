"""WhatsApp Cloud API sender plus a local mock implementation."""

from __future__ import annotations

import logging
from functools import lru_cache
import uuid
from dataclasses import dataclass
from typing import Protocol

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.core.config import get_settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SendResult:
    wa_message_id: str
    status: str = "sent"


class WhatsAppError(Exception):
    def __init__(self, code: str, *, retryable: bool) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class RetryableWhatsAppError(WhatsAppError):
    def __init__(self, code: str) -> None:
        super().__init__(code, retryable=True)


class WhatsAppClient(Protocol):
    def send_text(self, recipient: str, text: str) -> SendResult: ...


class MockWhatsAppClient:
    """Local stand-in: records a fake message id instead of calling Meta."""

    def send_text(self, recipient: str, text: str) -> SendResult:
        message_id = f"mock-{uuid.uuid4().hex}"
        logger.info(
            "whatsapp_mock_sent",
            extra={"wa_message_id": message_id, "status_code": 200},
        )
        return SendResult(wa_message_id=message_id)


class CloudWhatsAppClient:
    def __init__(
        self,
        *,
        access_token: str,
        phone_number_id: str,
        api_version: str,
        timeout_seconds: float,
    ) -> None:
        self._url = (
            f"https://graph.facebook.com/{api_version}/"
            f"{phone_number_id}/messages"
        )
        self._headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        }
        self._timeout = timeout_seconds

    def send_text(self, recipient: str, text: str) -> SendResult:
        body = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": recipient,
            "type": "text",
            "text": {"preview_url": False, "body": text[:4096]},
        }

        response = self._post(body)

        try:
            data = response.json()
            message_id = data["messages"][0]["id"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise WhatsAppError(
                "invalid_send_response", retryable=True
            ) from exc

        logger.info(
            "whatsapp_sent",
            extra={"wa_message_id": message_id, "status_code": response.status_code},
        )
        return SendResult(wa_message_id=message_id)

    @retry(
        retry=retry_if_exception_type(RetryableWhatsAppError),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
        reraise=True,
    )
    def _post(self, body: dict) -> httpx.Response:
        try:
            response = httpx.post(
                self._url,
                headers=self._headers,
                json=body,
                timeout=self._timeout,
            )
        except httpx.HTTPError as exc:
            raise RetryableWhatsAppError("network_error") from exc

        if response.status_code == 429 or response.status_code >= 500:
            raise RetryableWhatsAppError(f"http_{response.status_code}")

        if response.status_code >= 400:
            error_code = _safe_error_code(response)
            logger.warning(
                "whatsapp_send_rejected",
                extra={"status_code": response.status_code, "error_code": error_code},
            )
            raise WhatsAppError(error_code, retryable=False)

        return response


def _safe_error_code(response: httpx.Response) -> str:
    try:
        data = response.json()
        code = (data.get("error") or {}).get("code")
        return str(code)[:64] if code is not None else "api_error"
    except ValueError:
        return "api_error"


@lru_cache
def get_whatsapp_client() -> WhatsAppClient:
    settings = get_settings()
    if settings.whatsapp_provider == "mock":
        return MockWhatsAppClient()

    token = settings.whatsapp_token
    phone_number_id = settings.whatsapp_phone_number_id
    if not token or not phone_number_id:
        raise RuntimeError("WhatsApp Cloud credentials are not configured")

    return CloudWhatsAppClient(
        access_token=token,
        phone_number_id=phone_number_id,
        api_version=settings.whatsapp_api_version,
        timeout_seconds=settings.whatsapp_timeout_seconds,
    )
