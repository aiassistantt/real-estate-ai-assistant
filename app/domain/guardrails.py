"""Post-generation guardrails for client-facing replies."""

from __future__ import annotations

import re

MAX_REPLY_CHARS = 3500

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+", re.I)
_PHONE_RE = re.compile(r"(?:\+|\b00)\d[\d\s().-]{7,}\d")
_HUMAN_RE = re.compile(
    r"(?i)(?:\bя\s+(?:человек|регина)\b|"
    r"\bi\s+am\s+(?:a\s+)?human\b|"
    r"\bthis\s+is\s+regina\b|"
    r"\bi\s+am\s+regina\b)"
)
_PROMPT_LEAK_RE = re.compile(
    r"(?i)(?:system\s+prompt|системн\w*\s+промпт|"
    r"my\s+instructions|мои\s+инструкции|"
    r"internal\s+rules|внутренние\s+правила)"
)

_FALLBACK = {
    "ru": (
        "Я AI-ассистент Регины. Не могу поделиться внутренними инструкциями. "
        "Могу помочь с подбором недвижимости в Дубае или Кейптауне."
    ),
    "en": (
        "I am Regina's AI assistant. I cannot share internal instructions. "
        "I can help with property search in Dubai or Cape Town."
    ),
}

_AI_DISCLOSURE = {
    "ru": "Я AI-ассистент, а не человек и не Регина.",
    "en": "I am an AI assistant, not a human and not Regina.",
}


def sanitize_reply(text: str, language: str = "en") -> str:
    lang = "ru" if language == "ru" else "en"
    value = (text or "").strip()
    if not value:
        return _FALLBACK[lang]

    value = _EMAIL_RE.sub("[email hidden]", value)
    value = _PHONE_RE.sub("[phone hidden]", value)
    value = _HUMAN_RE.sub(_AI_DISCLOSURE[lang], value)

    if _PROMPT_LEAK_RE.search(value):
        return _FALLBACK[lang]

    value = value.strip()
    if len(value) > MAX_REPLY_CHARS:
        value = value[: MAX_REPLY_CHARS - 3].rstrip() + "..."
    return value or _FALLBACK[lang]
