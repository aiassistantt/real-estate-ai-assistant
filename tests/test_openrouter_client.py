import json

import httpx
import pytest

from app.integrations.ai.client import (
    AIError,
    HistoryMessage,
    OpenRouterAIClient,
    RetryableAIError,
)


def _client(handler) -> OpenRouterAIClient:
    client = OpenRouterAIClient(
        api_key="test-openrouter-key",
        model="deepseek/deepseek-v4.1-flash-1017",
        base_url="https://openrouter.ai/api/v1",
        max_tokens=123,
        timeout_seconds=5,
        app_title="Real Estate AI Assistant",
        http_referer="https://hansslanda.ru",
    )
    client._http = httpx.Client(
        base_url="https://openrouter.ai/api/v1/",
        headers=dict(client._http.headers),
        transport=httpx.MockTransport(handler),
    )
    return client


def test_openrouter_request_and_response() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["title"] = request.headers.get("x-title")
        captured["referer"] = request.headers.get("http-referer")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Hi from DeepSeek"}}]},
        )

    result = _client(handler).generate_reply(
        [HistoryMessage(role="user", content="Hello")]
    )

    assert result == "Hi from DeepSeek"
    assert captured["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert captured["auth"] == "Bearer test-openrouter-key"
    assert captured["title"] == "Real Estate AI Assistant"
    assert captured["referer"] == "https://hansslanda.ru"

    body = captured["body"]
    assert body["model"] == "deepseek/deepseek-v4.1-flash-1017"
    assert body["max_tokens"] == 123
    assert body["temperature"] == 0.3
    assert body["messages"][0]["role"] == "system"
    assert body["messages"][-1] == {"role": "user", "content": "Hello"}


def test_openrouter_rejects_empty_choices() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    with pytest.raises(AIError):
        _client(handler).generate_reply(
            [HistoryMessage(role="user", content="Hello")]
        )


def test_openrouter_retries_on_429() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(429, json={"error": {"code": 429}})
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "ok"}}]}
        )

    client = _client(handler)
    assert client.generate_reply(
        [HistoryMessage(role="user", content="Hi")]
    ) == "ok"
    assert calls["count"] == 2


def test_retryable_error_is_marked_retryable() -> None:
    assert RetryableAIError("network_error").retryable is True
