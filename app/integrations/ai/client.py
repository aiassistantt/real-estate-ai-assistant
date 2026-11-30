"""AI provider integration: Anthropic Claude plus a deterministic mock."""

from __future__ import annotations

import logging
from functools import lru_cache
import re
from dataclasses import dataclass
from typing import Literal, Protocol

import httpx
from anthropic import Anthropic, AnthropicError
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.core.config import get_settings
from app.integrations.ai.prompts import SYSTEM_PROMPT

logger = logging.getLogger(__name__)

_CYRILLIC = re.compile(r"[А-Яа-яЁё]")

MOCK_REPLY_RU = (
    "Спасибо за сообщение! Я помощник Регины по недвижимости в Дубае и "
    "Кейптауне. Подскажите, пожалуйста, вас интересует Дубай или Кейптаун?"
)
MOCK_REPLY_EN = (
    "Thanks for your message! I am Regina's assistant for real estate in "
    "Dubai and Cape Town. Are you looking in Dubai or Cape Town?"
)


@dataclass(frozen=True)
class HistoryMessage:
    role: Literal["user", "assistant"]
    content: str


class AIError(Exception):
    def __init__(self, code: str, *, retryable: bool = True) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class RetryableAIError(AIError):
    def __init__(self, code: str) -> None:
        super().__init__(code, retryable=True)


class AIClient(Protocol):
    def generate_reply(self, history: list[HistoryMessage]) -> str: ...


class MockAIClient:
    """Local stand-in that returns a safe, deterministic first question."""

    def generate_reply(self, history: list[HistoryMessage]) -> str:
        last_user = next(
            (m.content for m in reversed(history) if m.role == "user"), ""
        )
        return MOCK_REPLY_RU if _CYRILLIC.search(last_user) else MOCK_REPLY_EN


class AnthropicAIClient:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        max_tokens: int,
        timeout_seconds: float,
    ) -> None:
        self._client = Anthropic(
            api_key=api_key,
            timeout=timeout_seconds,
            max_retries=2,
        )
        self._model = model
        self._max_tokens = max_tokens

    def generate_reply(self, history: list[HistoryMessage]) -> str:
        messages = _coalesce_roles(history)
        if not messages or messages[-1]["role"] != "user":
            raise AIError("empty_history", retryable=False)

        try:
            response = self._client.messages.create(
                model=self._model,
                max_tokens=self._max_tokens,
                system=SYSTEM_PROMPT,
                messages=messages,
            )
        except AnthropicError as exc:
            logger.warning(
                "anthropic_request_failed",
                extra={"error_code": type(exc).__name__},
            )
            raise AIError(type(exc).__name__, retryable=True) from exc

        text = "".join(
            block.text
            for block in response.content
            if getattr(block, "type", None) == "text"
        ).strip()

        if not text:
            raise AIError("empty_completion", retryable=True)
        return text[:4096]


class OpenRouterAIClient:
    """OpenRouter chat-completions client (OpenAI-compatible API)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str,
        max_tokens: int,
        timeout_seconds: float,
        app_title: str,
        http_referer: str | None = None,
    ) -> None:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "X-Title": app_title,
        }
        if http_referer:
            headers["HTTP-Referer"] = http_referer

        self._http = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            headers=headers,
            timeout=httpx.Timeout(timeout_seconds),
        )
        self._model = model
        self._max_tokens = max_tokens

    def generate_reply(self, history: list[HistoryMessage]) -> str:
        messages = _coalesce_roles(history)
        if not messages or messages[-1]["role"] != "user":
            raise AIError("empty_history", retryable=False)

        payload = {
            "model": self._model,
            "max_tokens": self._max_tokens,
            "temperature": 0.3,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                *messages,
            ],
        }

        response = self._post(payload)

        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning("openrouter_invalid_response")
            raise AIError("invalid_response", retryable=True) from exc

        if not isinstance(content, str) or not content.strip():
            raise AIError("empty_completion", retryable=True)
        return content.strip()[:4096]

    @retry(
        retry=retry_if_exception_type(RetryableAIError),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
        reraise=True,
    )
    def _post(self, payload: dict) -> httpx.Response:
        try:
            response = self._http.post("chat/completions", json=payload)
        except httpx.HTTPError as exc:
            raise RetryableAIError("network_error") from exc

        if response.status_code == 429 or response.status_code >= 500:
            raise RetryableAIError(f"http_{response.status_code}")

        if response.status_code >= 400:
            logger.warning(
                "openrouter_request_rejected",
                extra={"status_code": response.status_code},
            )
            raise AIError(
                f"http_{response.status_code}", retryable=False
            )

        return response


def _coalesce_roles(
    history: list[HistoryMessage],
) -> list[dict[str, str]]:
    """Merge consecutive same-role turns and drop a leading assistant turn."""
    merged: list[dict[str, str]] = []
    for item in history:
        if not item.content.strip():
            continue
        if merged and merged[-1]["role"] == item.role:
            merged[-1]["content"] += "\n\n" + item.content
        else:
            merged.append({"role": item.role, "content": item.content})

    while merged and merged[0]["role"] != "user":
        merged.pop(0)
    return merged


@lru_cache
def get_ai_client() -> AIClient:
    settings = get_settings()
    if settings.ai_provider == "mock":
        return MockAIClient()

    if settings.ai_provider == "openrouter":
        openrouter_key = settings.openrouter_key
        if not openrouter_key:
            raise RuntimeError("OPENROUTER_API_KEY is not configured")
        return OpenRouterAIClient(
            api_key=openrouter_key,
            model=settings.openrouter_model,
            base_url=settings.openrouter_base_url,
            max_tokens=settings.openrouter_max_tokens,
            timeout_seconds=settings.openrouter_timeout_seconds,
            app_title=settings.openrouter_app_title,
            http_referer=settings.openrouter_http_referer,
        )

    api_key = settings.anthropic_key
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not configured")

    return AnthropicAIClient(
        api_key=api_key,
        model=settings.anthropic_model,
        max_tokens=settings.anthropic_max_tokens,
        timeout_seconds=settings.anthropic_timeout_seconds,
    )
