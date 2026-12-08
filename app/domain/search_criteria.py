"""Search criteria for the real-estate agent search flow."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx

from app.core.config import get_settings
from app.integrations.ai.extraction import _parse_json, _regex_extract

logger = logging.getLogger(__name__)

CRITERIA_FIELDS = (
    "city",
    "deal_type",
    "property_type",
    "bedrooms",
    "budget_min",
    "budget_max",
    "currency",
    "furnished",
    "areas",
    "timeline",
    "purpose",
)

EXTRACTION_PROMPT = """You extract property search criteria for a real estate agent.

Return ONLY a JSON object:
{
  "city": "dubai" | "cape_town" | null,
  "deal_type": "rent" | "buy" | null,
  "property_type": "apartment" | "villa" | "townhouse" | "house" | "office" | "land" | null,
  "bedrooms": integer | null,
  "budget_min": number | null,
  "budget_max": number | null,
  "currency": "AED" | "ZAR" | "USD" | "EUR" | "RUB" | null,
  "furnished": true | false | null,
  "areas": ["area name", ...],
  "timeline": "immediate" | "30_days" | "1_3_months" | "3_6_months" | "6_plus" | null,
  "purpose": "living" | "investment" | null
}

Rules:
- Use null when the agent did not state a value. Never guess.
- "до 600к" means budget_max = 600000. "от 500к" means budget_min = 500000.
- "4 спальни", "4BR", "4 bedrooms" mean bedrooms = 4.
- "с мебелью" means furnished = true; "без мебели" means furnished = false.
- Areas are names such as Dubai Marina, Jumeirah Golf Estates, Crofters Valley, Noordhoek.
- The previous criteria are context for short follow-ups like "а теперь до 600к".
- Return only fields that are stated in the latest message or changed by it; null otherwise.
- Do not add text outside the JSON.
"""

_KNOWN_AREAS = (
    "dubai marina",
    "jumeirah golf estates",
    "al andalus",
    "arabian ranches",
    "dubai hills",
    "business bay",
    "palm jumeirah",
    "downtown dubai",
    "crofters valley",
    "noordhoek",
    "cape town",
    "western cape",
)


@dataclass
class SearchCriteria:
    city: str | None = None
    deal_type: str | None = None
    property_type: str | None = None
    bedrooms: int | None = None
    budget_min: float | None = None
    budget_max: float | None = None
    currency: str | None = None
    furnished: bool | None = None
    areas: list[str] = field(default_factory=list)
    timeline: str | None = None
    purpose: str | None = None
    raw_query: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _bedrooms_from_text(text: str) -> int | None:
    match = re.search(
        r"(\d+)\s*(?:спал\w*|bedrooms?|beds?|br)\b", text, re.I
    )
    if match:
        return int(match.group(1))
    match = re.search(r"\b(\d+)\s*br\b", text, re.I)
    return int(match.group(1)) if match else None


def _furnished_from_text(text: str) -> bool | None:
    value = text.lower()
    if "unfurnished" in value or "без мебел" in value:
        return False
    if "furnished" in value or "с мебел" in value or "мебел" in value:
        return True
    return None


def _areas_from_text(text: str) -> list[str]:
    value = text.lower()
    return [area for area in _KNOWN_AREAS if area in value]


def _scale_budget(amount: float, text: str) -> float:
    value = text.lower()
    if re.search(r"\d\s*(?:k|к|тыс\w*)\b", value) and amount < 1_000:
        return amount * 1_000
    if re.search(
        r"\d\s*(?:m|млн|миллион\w*|million)\b", value
    ) and amount < 1_000_000:
        return amount * 1_000_000
    return amount


def _budget_from_text(text: str, fallback_min: Any, fallback_max: Any) -> tuple:
    value = text.lower()
    amount = fallback_max if fallback_max is not None else fallback_min
    if amount is None:
        return None, None
    amount = _scale_budget(float(amount), text)
    has_min = any(marker in value for marker in ("от ", "from ", "минимум", "min "))
    has_max = any(
        marker in value
        for marker in ("до ", "under", "max ", "не дороже", "бюджет до")
    )
    if has_min and not has_max:
        return amount, None
    return None, amount


def fallback_search_criteria(
    text: str, previous: dict[str, Any] | None = None
) -> dict[str, Any]:
    base = _regex_extract(text)
    budget_min, budget_max = _budget_from_text(
        text, base.get("budget_min"), base.get("budget_max")
    )
    return {
        "city": base.get("city") if base.get("city") != "unknown" else None,
        "deal_type": base.get("deal_type") if base.get("deal_type") != "unknown" else None,
        "property_type": (
            base.get("property_type")
            if base.get("property_type") != "unknown"
            else None
        ),
        "bedrooms": _bedrooms_from_text(text),
        "budget_min": budget_min,
        "budget_max": budget_max,
        "currency": (
            base.get("currency") if base.get("currency") != "unknown" else None
        ),
        "furnished": _furnished_from_text(text),
        "areas": _areas_from_text(text),
        "timeline": (
            base.get("timeline") if base.get("timeline") != "unknown" else None
        ),
        "purpose": (
            base.get("purpose") if base.get("purpose") != "unknown" else None
        ),
        "raw_query": text,
    }



_PROPERTY_TYPES = {"apartment", "villa", "townhouse", "house", "office", "land"}
_CURRENCIES = {"AED", "ZAR", "USD", "EUR", "RUB"}


def _norm_city(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lower().replace("_", " ").replace("-", " ")
    if "dubai" in text:
        return "dubai"
    if "cape town" in text or "capetown" in text or "кейптаун" in text:
        return "cape_town"
    return None


def _norm_deal(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if "rent" in text or "аренд" in text:
        return "rent"
    if "buy" in text or "sale" in text or "покуп" in text:
        return "buy"
    return None


def _norm_property_type(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    for candidate in _PROPERTY_TYPES:
        if candidate in text:
            return candidate
    return None


def _norm_currency(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().upper()
    for code in _CURRENCIES:
        if code in text:
            return code
    return None


def _norm_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "yes", "1", "furnished", "с мебелью"):
            return True
        if text in ("false", "no", "0", "unfurnished", "без мебели"):
            return False
    return None


def _norm_float(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.replace(" ", "").replace(",", "."))
        except ValueError:
            return None
    return None


def _norm_int(value: Any) -> int | None:
    number = _norm_float(value)
    return int(number) if number is not None else None


def _normalize_llm_result(
    result: dict[str, Any], fallback: dict[str, Any]
) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    normalized["city"] = _norm_city(result.get("city")) or fallback.get("city")
    normalized["deal_type"] = _norm_deal(result.get("deal_type")) or fallback.get("deal_type")
    normalized["property_type"] = (
        _norm_property_type(result.get("property_type"))
        or fallback.get("property_type")
    )
    normalized["bedrooms"] = (
        _norm_int(result.get("bedrooms"))
        if result.get("bedrooms") not in (None, "")
        else fallback.get("bedrooms")
    )
    normalized["budget_min"] = (
        _norm_float(result.get("budget_min"))
        if result.get("budget_min") not in (None, "")
        else fallback.get("budget_min")
    )
    normalized["budget_max"] = (
        _norm_float(result.get("budget_max"))
        if result.get("budget_max") not in (None, "")
        else fallback.get("budget_max")
    )
    normalized["currency"] = (
        _norm_currency(result.get("currency")) or fallback.get("currency")
    )
    normalized["furnished"] = (
        _norm_bool(result.get("furnished"))
        if result.get("furnished") not in (None, "")
        else fallback.get("furnished")
    )
    areas = result.get("areas")
    normalized["areas"] = (
        [str(area).strip() for area in areas if str(area).strip()]
        if isinstance(areas, list)
        else fallback.get("areas") or []
    )
    normalized["timeline"] = result.get("timeline") or fallback.get("timeline")
    normalized["purpose"] = result.get("purpose") or fallback.get("purpose")
    normalized["raw_query"] = result.get("raw_query") or fallback.get("raw_query", "")
    return normalized

def extract_search_criteria(
    text: str, previous: dict[str, Any] | None = None, language: str = "en"
) -> dict[str, Any]:
    fallback = fallback_search_criteria(text, previous)
    settings = get_settings()
    if settings.ai_provider != "openrouter" or not settings.openrouter_key:
        return fallback

    prompt = (
        f"Previous criteria: {json.dumps(previous or {}, ensure_ascii=False)}\n"
        f"Latest agent message: {text}\n"
        f"Language: {language}\n"
    )
    try:
        response = httpx.post(
            settings.openrouter_base_url.rstrip("/") + "/chat/completions",
            headers={"Authorization": f"Bearer {settings.openrouter_key}"},
            json={
                "model": settings.openrouter_model,
                "max_tokens": 700,
                "temperature": 0.1,
                "messages": [
                    {"role": "system", "content": EXTRACTION_PROMPT},
                    {"role": "user", "content": prompt},
                ],
            },
            timeout=45,
        )
        if response.status_code != 200:
            return fallback
        content = response.json()["choices"][0]["message"].get("content") or ""
        parsed = _parse_json(content)
        if not parsed:
            return fallback
        result = {field: parsed.get(field) for field in CRITERIA_FIELDS}
        for field, value in fallback.items():
            if result.get(field) in (None, "", []):
                result[field] = value
        result["raw_query"] = text
        return _normalize_llm_result(result, fallback)
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        logger.warning(
            "search_criteria_extraction_failed",
            extra={"error_code": type(exc).__name__},
        )
        return fallback


def merge_criteria(
    previous: dict[str, Any], new: dict[str, Any]
) -> dict[str, Any]:
    merged = dict(previous or {})
    for field in CRITERIA_FIELDS:
        value = new.get(field)
        if value in (None, "", []):
            continue
        if field == "areas" and isinstance(value, list):
            merged["areas"] = list(dict.fromkeys([*(merged.get("areas") or []), *value]))
        else:
            merged[field] = value
    merged["raw_query"] = new.get("raw_query") or previous.get("raw_query", "")
    return merged


def missing_fields(criteria: dict[str, Any]) -> list[str]:
    missing = []
    if not criteria.get("city"):
        missing.append("city")
    if not criteria.get("deal_type"):
        missing.append("deal_type")
    if criteria.get("budget_max") is None and criteria.get("budget_min") is None:
        missing.append("budget")
    elif not criteria.get("currency"):
        missing.append("currency")
    return missing


_QUESTIONS = {
    "city": (
        "В каком городе ищем — Дубай или Кейптаун?",
        "Which city should I search — Dubai or Cape Town?",
    ),
    "deal_type": (
        "Это аренда или покупка?",
        "Is this a rental or a purchase?",
    ),
    "budget": (
        "Какой бюджет?",
        "What budget should I use?",
    ),
    "currency": (
        "В какой валюте бюджет?",
        "Which currency is the budget in?",
    ),
}


def question_for_missing(field: str, language: str) -> str:
    ru, en = _QUESTIONS[field]
    return ru if language == "ru" else en


def _ru_count(number: int, one: str, few: str, many: str) -> str:
    if number % 10 == 1 and number % 100 != 11:
        return one
    if 2 <= number % 10 <= 4 and not 12 <= number % 100 <= 14:
        return few
    return many


def criteria_summary(criteria: dict[str, Any], language: str = "en") -> str:
    city = {"dubai": "Дубай" if language == "ru" else "Dubai",
            "cape_town": "Кейптаун" if language == "ru" else "Cape Town"}.get(
        criteria.get("city") or "", criteria.get("city") or "?"
    )
    deal = {"rent": "аренда" if language == "ru" else "rent",
            "buy": "покупка" if language == "ru" else "buy"}.get(
        criteria.get("deal_type") or "", criteria.get("deal_type") or "?"
    )
    type_map = {
        "apartment": "квартира" if language == "ru" else "apartment",
        "villa": "вилла" if language == "ru" else "villa",
        "townhouse": "таунхаус" if language == "ru" else "townhouse",
        "house": "дом" if language == "ru" else "house",
        "office": "офис" if language == "ru" else "office",
        "land": "участок" if language == "ru" else "land",
    }
    parts = [city, deal]
    if criteria.get("property_type"):
        parts.append(type_map.get(criteria["property_type"], criteria["property_type"]))
    if criteria.get("bedrooms"):
        bedrooms = int(criteria["bedrooms"])
        parts.append(
            f"{bedrooms} {_ru_count(bedrooms, 'спальня', 'спальни', 'спален')}"
            if language == "ru"
            else f"{bedrooms} bedrooms"
        )
    if criteria.get("budget_max") or criteria.get("budget_min"):
        def _format_amount(amount: Any) -> str:
            return f"{float(amount):,.0f}".replace(",", " ")

        if criteria.get("budget_min") and not criteria.get("budget_max"):
            budget = f"от {_format_amount(criteria['budget_min'])}"
        elif criteria.get("budget_max") and not criteria.get("budget_min"):
            budget = f"до {_format_amount(criteria['budget_max'])}"
        else:
            budget = (
                f"{_format_amount(criteria['budget_min'])}-"
                f"{_format_amount(criteria['budget_max'])}"
            )
        period = ""
        if criteria.get("deal_type") == "rent":
            if criteria.get("city") == "dubai":
                period = " в год" if language == "ru" else " per year"
            elif criteria.get("city") == "cape_town":
                period = " в месяц" if language == "ru" else " per month"
        parts.append(
            f"{budget} {criteria.get('currency') or ''}{period}".strip()
        )
    if criteria.get("furnished") is True:
        parts.append("с мебелью" if language == "ru" else "furnished")
    elif criteria.get("furnished") is False:
        parts.append("без мебели" if language == "ru" else "unfurnished")
    if criteria.get("areas"):
        parts.append(
            ", ".join(str(area).title() for area in criteria["areas"])
        )
    return " · ".join(parts)
