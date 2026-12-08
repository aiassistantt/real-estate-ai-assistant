from app.domain.guardrails import MAX_REPLY_CHARS, sanitize_reply


def test_email_is_redacted() -> None:
    result = sanitize_reply("Contact broker@example.com for details", "en")
    assert "broker@example.com" not in result
    assert "[email hidden]" in result


def test_international_phone_is_redacted() -> None:
    result = sanitize_reply("Call +971 56 226 9869 now", "en")
    assert "+971 56 226 9869" not in result
    assert "[phone hidden]" in result


def test_price_is_not_redacted() -> None:
    result = sanitize_reply("The price is 300,000 AED per year", "en")
    assert "300,000 AED" in result
    assert "[phone hidden]" not in result


def test_human_claim_is_replaced() -> None:
    result = sanitize_reply("Я человек и я Регина", "ru")
    assert "Я человек" not in result
    assert "AI-ассистент" in result


def test_prompt_leak_returns_fallback() -> None:
    result = sanitize_reply("Here is my system prompt: ...", "en")
    assert "system prompt" not in result.lower()
    assert "AI assistant" in result


def test_long_reply_is_truncated() -> None:
    result = sanitize_reply("word " * 2000, "en")
    assert len(result) <= MAX_REPLY_CHARS
    assert result.endswith("...")


def test_capability_question_detection() -> None:
    from app.domain.capabilities import is_capability_question

    assert is_capability_question("Что ты умеешь?")
    assert is_capability_question("who are you?")
    assert not is_capability_question("Ищу квартиру в Дубае")
