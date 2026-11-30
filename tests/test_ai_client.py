from types import SimpleNamespace

from app.integrations.ai.client import (
    AnthropicAIClient,
    HistoryMessage,
    _coalesce_roles,
)


def test_anthropic_request_shape_without_temperature() -> None:
    client = AnthropicAIClient(
        api_key="test-key",
        model="claude-sonnet-4-5",
        max_tokens=100,
        timeout_seconds=5,
    )
    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text="Hello from Claude")]
        )

    client._client.messages.create = fake_create  # type: ignore[method-assign]

    result = client.generate_reply(
        [HistoryMessage(role="user", content="Hi")]
    )

    assert result == "Hello from Claude"
    assert captured["model"] == "claude-sonnet-4-5"
    assert captured["max_tokens"] == 100
    assert captured["system"]
    assert captured["messages"] == [{"role": "user", "content": "Hi"}]
    assert "temperature" not in captured


def test_coalesce_roles_merges_and_drops_leading_assistant() -> None:
    history = [
        HistoryMessage(role="assistant", content="stale"),
        HistoryMessage(role="user", content="one"),
        HistoryMessage(role="user", content="two"),
        HistoryMessage(role="assistant", content="reply"),
        HistoryMessage(role="user", content="three"),
    ]

    assert _coalesce_roles(history) == [
        {"role": "user", "content": "one\n\ntwo"},
        {"role": "assistant", "content": "reply"},
        {"role": "user", "content": "three"},
    ]
