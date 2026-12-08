"""Deterministic slot policy and lead scoring.

The LLM extracts values; this module owns the flow, the next question and the
temperature. The model never decides hot/warm/cold.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any

RULE_VERSION = "2026-11-27"
HOT_THRESHOLD = int(os.getenv("QUALIFICATION_HOT_THRESHOLD", "70"))
WARM_THRESHOLD = int(os.getenv("QUALIFICATION_WARM_THRESHOLD", "40"))

SLOT_ORDER = (
    "city",
    "deal_type",
    "property_type",
    "budget",
    "currency",
    "timeline",
    "purpose",
)

SLOT_QUESTIONS = {
    "city": {
        "ru": "В каком городе вы ищете недвижимость — Дубай или Кейптаун?",
        "en": "Are you looking in Dubai or Cape Town?",
    },
    "deal_type": {
        "ru": "Вы хотите купить или арендовать недвижимость?",
        "en": "Are you looking to buy or rent?",
    },
    "property_type": {
        "ru": "Какая недвижимость интересует: квартира, вилла, таунхаус, дом, офис или участок?",
        "en": "What type of property are you looking for: apartment, villa, townhouse, house, office or land?",
    },
    "budget": {
        "ru": "Какой бюджет и в какой валюте вы рассматриваете?",
        "en": "What budget and currency are you considering?",
    },
    "currency": {
        "ru": "В какой валюте удобно обсуждать бюджет — AED, ZAR, USD или EUR?",
        "en": "Which currency should we use for the budget — AED, ZAR, USD or EUR?",
    },
    "timeline": {
        "ru": "В какие сроки планируете принять решение?",
        "en": "What is your decision timeline?",
    },
    "purpose": {
        "ru": "Это для себя или как инвестиция?",
        "en": "Is this for your own use or as an investment?",
    },
}

UNKNOWN = "unknown"
MANDATORY_RETRY = {"city", "deal_type", "budget", "currency", "timeline"}
UNKNOWN_VALUES = {"", "unknown", "none", "null", "не знаю", "не указано"}


def detect_language(text: str) -> str:
    return "ru" if re.search(r"[А-Яа-яЁё]", text or "") else "en"


def is_question(text: str) -> bool:
    value = (text or "").lower()
    if "?" in value:
        return True
    markers = (
        "сколько",
        "цена",
        "стоимость",
        "какой",
        "какая",
        "какие",
        "есть ли",
        "можно ли",
        "что ",
        "как ",
        "where",
        "how much",
        "what",
        "which",
        "is there",
        "can i",
        "do you",
    )
    return any(marker in value for marker in markers)


def _normalize_text(value: Any) -> str:
    return str(value).strip().lower() if value is not None else ""


def _normalize_value(key: str, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if value.lower() in UNKNOWN_VALUES:
            return None

    if key == "city":
        v = _normalize_text(value)
        if "dubai" in v or "дуба" in v:
            return "dubai"
        if "cape" in v or "кейптаун" in v or "keiptaun" in v:
            return "cape_town"
        return None
    if key == "deal_type":
        v = _normalize_text(value)
        if any(x in v for x in ("rent", "аренд", "снять", "сдам", "съём", "съем")):
            return "rent"
        if any(x in v for x in ("buy", "покуп", "купить", "приобрест")):
            return "buy"
        return None
    if key == "property_type":
        v = _normalize_text(value)
        if "apartment" in v or "квартир" in v or "апартамент" in v:
            return "apartment"
        if "villa" in v or "вилл" in v:
            return "villa"
        if "townhouse" in v or "таунхаус" in v:
            return "townhouse"
        if "house" in v or "дом" in v:
            return "house"
        if "office" in v or "офис" in v:
            return "office"
        if "land" in v or "участок" in v or "plot" in v:
            return "land"
        return None
    if key == "currency":
        v = _normalize_text(value).upper()
        for code in ("AED", "ZAR", "USD", "EUR", "RUB"):
            if code in v:
                return code
        if "дирхам" in v:
            return "AED"
        if "рэнд" in v or "ранд" in v:
            return "ZAR"
        if "$" in v or "доллар" in v:
            return "USD"
        if "€" in v or "евро" in v:
            return "EUR"
        if "руб" in v:
            return "RUB"
        return None
    if key == "timeline":
        v = _normalize_text(value)
        if v in {"immediate", "30_days", "1_3_months", "3_6_months", "6_plus"}:
            return v
        if any(x in v for x in ("immediate", "сразу", "немедленно", "сейчас")):
            return "immediate"
        if any(x in v for x in ("1-3", "1–3", "2-3", "2–3", "3 месяц", "3 month")):
            return "1_3_months"
        if any(x in v for x in ("3-6", "3–6")):
            return "3_6_months"
        if any(
            x in v
            for x in ("6+", "6 месяц", "6 month", "полгода", "пол года", "год", "year", "позже")
        ):
            return "6_plus"
        if any(x in v for x in ("30", "месяц", "month")):
            return "30_days"
        return None
    if key == "purpose":
        v = _normalize_text(value)
        if any(x in v for x in ("invest", "инвест")):
            return "investment"
        if any(x in v for x in ("live", "living", "себя", "жить", "прожив")):
            return "living"
        return None
    if key == "financing":
        v = _normalize_text(value)
        if "preapproved" in v or "pre-approved" in v or "одобрен" in v:
            return "preapproved"
        if "cash" in v or "налич" in v:
            return "cash"
        if "mortgage" in v or "ипотек" in v:
            return "mortgage"
        return None
    return value


def merge_extracted(
    slots: dict[str, dict[str, Any]], extracted: dict[str, Any]
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Merge LLM extraction into current slots without erasing known values."""
    changed: list[str] = []
    budget_min = extracted.get("budget_min")
    budget_max = extracted.get("budget_max")
    confidence = float(extracted.get("confidence") or 0.0)

    updates: dict[str, Any] = {}
    for key in ("city", "deal_type", "property_type", "currency", "timeline", "purpose", "financing"):
        normalized = _normalize_value(key, extracted.get(key))
        if normalized is not None:
            updates[key] = normalized

    if budget_min is not None or budget_max is not None:
        try:
            value = {
                "min": float(budget_min) if budget_min is not None else None,
                "max": float(budget_max) if budget_max is not None else None,
            }
            if value["min"] is not None or value["max"] is not None:
                updates["budget"] = value
        except (TypeError, ValueError):
            pass

    for key, value in updates.items():
        current = slots.get(key) or {}
        current_value = current.get("value")
        if current.get("status") == "answered" and current_value == value:
            continue
        slots[key] = {
            **current,
            "value": value,
            "status": "answered",
            "confidence": confidence,
        }
        changed.append(key)

    return slots, changed


def slot_value(slots: dict[str, dict[str, Any]], key: str) -> Any:
    return (slots.get(key) or {}).get("value")


def is_answered(slots: dict[str, dict[str, Any]], key: str) -> bool:
    return (slots.get(key) or {}).get("status") == "answered" and slot_value(
        slots, key
    ) not in (None, "")


def next_slot(slots: dict[str, dict[str, Any]]) -> str | None:
    """Return the next slot to ask.

    Mandatory slots may be re-asked once if the client ignored the question.
    Optional slots are asked only once. Answered slots are never repeated.
    """
    for key in SLOT_ORDER:
        if key == "currency":
            if is_answered(slots, "budget") and not is_answered(slots, "currency"):
                item = slots.get("currency") or {}
                if item.get("asked_count", 0) < 2:
                    return "currency"
            continue
        if key == "budget":
            if not is_answered(slots, "budget"):
                item = slots.get("budget") or {}
                if item.get("asked_count", 0) < 2:
                    return "budget"
            continue
        if not is_answered(slots, key):
            item = slots.get(key) or {}
            max_asks = 2 if key in MANDATORY_RETRY else 1
            if item.get("asked_count", 0) < max_asks:
                return key
    return None


def question_for(slot: str, language: str) -> str:
    return SLOT_QUESTIONS.get(slot, {}).get(language, SLOT_QUESTIONS.get(slot, {}).get("en", ""))


@dataclass
class ScoreResult:
    score: int
    temperature: str
    reasons: list[dict[str, Any]] = field(default_factory=list)
    hard_trigger: bool = False
    rule_version: str = RULE_VERSION


def _budget_max(slots: dict[str, dict[str, Any]]) -> float | None:
    value = slot_value(slots, "budget")
    if isinstance(value, dict):
        try:
            return float(value.get("max") or value.get("min") or 0) or None
        except (TypeError, ValueError):
            return None
    return None


def evaluate(
    slots: dict[str, dict[str, Any]],
    signals: dict[str, Any] | None = None,
) -> ScoreResult:
    signals = signals or {}
    score = 0
    reasons: list[dict[str, Any]] = []
    hard = False

    def add(rule: str, points: int) -> None:
        nonlocal score
        score += points
        reasons.append({"rule": rule, "points": points})

    if is_answered(slots, "city"):
        add("city_known", 5)
    if is_answered(slots, "deal_type"):
        add("deal_type_known", 5)
    if is_answered(slots, "property_type"):
        add("property_type_known", 10)
    if is_answered(slots, "budget") and is_answered(slots, "currency"):
        add("budget_and_currency_known", 20)

    timeline = slot_value(slots, "timeline")
    if timeline == "immediate":
        add("timeline_immediate", 25)
    elif timeline == "30_days":
        add("timeline_30_days", 25)
    elif timeline == "1_3_months":
        add("timeline_1_3_months", 15)
    elif timeline == "3_6_months":
        add("timeline_3_6_months", 5)
    elif timeline == "6_plus":
        add("timeline_6_plus", -10)

    purpose = slot_value(slots, "purpose")
    if purpose in ("living", "investment"):
        add("purpose_known", 10)

    financing = slot_value(slots, "financing") or signals.get("financing")
    if financing == "preapproved":
        add("financing_preapproved", 15)
        hard = True
    elif financing == "cash":
        add("financing_cash", 10)

    if signals.get("has_contact"):
        add("contact_known", 10)

    if signals.get("explicit_human_request"):
        hard = True
        reasons.append({"rule": "explicit_human_request", "points": 0, "hard": True})
    if signals.get("viewing_within_7_days"):
        hard = True
        reasons.append({"rule": "viewing_within_7_days", "points": 0, "hard": True})

    city = slot_value(slots, "city")
    currency = slot_value(slots, "currency")
    budget_max = _budget_max(slots)
    if city == "dubai" and currency == "AED" and budget_max and budget_max >= 2_000_000:
        hard = True
        reasons.append({"rule": "budget_above_dubai_threshold", "points": 0, "hard": True})
    if city == "cape_town" and currency == "ZAR" and budget_max and budget_max >= 10_000_000:
        hard = True
        reasons.append({"rule": "budget_above_cape_town_threshold", "points": 0, "hard": True})

    mandatory = all(
        is_answered(slots, key)
        for key in ("city", "deal_type", "budget", "currency", "timeline")
    )

    if hard:
        temperature = "hot"
    elif mandatory and score >= HOT_THRESHOLD:
        temperature = "hot"
    elif score >= WARM_THRESHOLD:
        temperature = "warm"
    else:
        temperature = "cold"

    return ScoreResult(
        score=score,
        temperature=temperature,
        reasons=reasons,
        hard_trigger=hard,
        rule_version=RULE_VERSION,
    )


def handoff_reason(score: ScoreResult, signals: dict[str, Any]) -> str | None:
    if signals.get("explicit_human_request"):
        return "explicit_request"
    if score.hard_trigger:
        return "hot_lead"
    return None
