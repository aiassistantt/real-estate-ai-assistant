"""Structured slot extraction from a free-form client message."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from app.core.config import get_settings
from app.domain.qualification import UNKNOWN

logger = logging.getLogger(__name__)

EXTRACTION_SYSTEM = """You extract structured real-estate lead data from a WhatsApp message.

Return ONLY a JSON object with these keys:
{
  "city": "dubai" | "cape_town" | "unknown",
  "deal_type": "rent" | "buy" | "unknown",
  "property_type": "apartment" | "villa" | "townhouse" | "house" | "office" | "land" | "unknown",
  "budget_min": number | null,
  "budget_max": number | null,
  "currency": "AED" | "ZAR" | "USD" | "EUR" | "RUB" | "unknown",
  "timeline": "immediate" | "30_days" | "1_3_months" | "3_6_months" | "6_plus" | "unknown",
  "purpose": "living" | "investment" | "unknown",
  "financing": "cash" | "mortgage" | "preapproved" | "unknown",
  "explicit_human_request": true | false,
  "viewing_within_7_days": true | false,
  "confidence": 0.0 to 1.0
}

Rules:
- Use "unknown" or null when the client did not state the value. Never guess.
- Do not infer currency from the city. If the client says "1.2 million" without a currency, use null.
- If a range is stated, fill budget_min and budget_max.
- explicit_human_request is true only when the client asks for a human, manager, Regina or a callback.
- viewing_within_7_days is true only when the client explicitly wants a viewing this week or sooner.
- Do not add any text outside the JSON.
"""


def _regex_extract(text: str) -> dict[str, Any]:
    value = (text or "").lower()
    result: dict[str, Any] = {
        "city": UNKNOWN,
        "deal_type": UNKNOWN,
        "property_type": UNKNOWN,
        "budget_min": None,
        "budget_max": None,
        "currency": UNKNOWN,
        "timeline": UNKNOWN,
        "purpose": UNKNOWN,
        "financing": UNKNOWN,
        "explicit_human_request": False,
        "viewing_within_7_days": False,
        "confidence": 0.5,
    }

    if "dubai" in value or "дуба" in value:
        result["city"] = "dubai"
    elif "cape town" in value or "кейптаун" in value:
        result["city"] = "cape_town"

    if any(x in value for x in ("аренд", "снять", "rent")):
        result["deal_type"] = "rent"
    elif any(x in value for x in ("покуп", "купить", "buy", "приобрест")):
        result["deal_type"] = "buy"

    if any(x in value for x in ("квартир", "апартамент", "apartment")):
        result["property_type"] = "apartment"
    elif any(x in value for x in ("вилл", "villa")):
        result["property_type"] = "villa"
    elif any(x in value for x in ("таунхаус", "townhouse")):
        result["property_type"] = "townhouse"
    elif any(x in value for x in ("дом", "house")):
        result["property_type"] = "house"
    elif any(x in value for x in ("офис", "office")):
        result["property_type"] = "office"
    elif any(x in value for x in ("участок", "land", "plot")):
        result["property_type"] = "land"

    for code, markers in {
        "AED": ("aed", "дирхам", "dirham"),
        "ZAR": ("zar", "рэнд", "ранд", "rand"),
        "USD": ("usd", "$", "доллар", "dollar"),
        "EUR": ("eur", "€", "евро", "euro"),
        "RUB": ("rub", "руб", "ruble"),
    }.items():
        if any(marker in value for marker in markers):
            result["currency"] = code
            break

    budget = _extract_budget(value)
    if budget:
        result["budget_min"], result["budget_max"] = budget

    if any(x in value for x in ("сразу", "немедленно", "immediate")):
        result["timeline"] = "immediate"
    elif any(x in value for x in ("1-3", "1–3", "2-3", "3 месяц", "3 month")):
        result["timeline"] = "1_3_months"
    elif any(x in value for x in ("3-6", "3–6")):
        result["timeline"] = "3_6_months"
    elif any(
        x in value
        for x in ("6+", "6 месяц", "6 month", "полгода", "пол года", "год", "year", "позже")
    ):
        result["timeline"] = "6_plus"
    elif any(x in value for x in ("месяц", "30 дн", "30 day", "month")):
        result["timeline"] = "30_days"

    if "инвест" in value or "invest" in value:
        result["purpose"] = "investment"
    elif any(x in value for x in ("для себя", "жить", "live", "living")):
        result["purpose"] = "living"

    if any(x in value for x in ("одобрен", "pre-approved", "preapproved")):
        result["financing"] = "preapproved"
    elif any(x in value for x in ("налич", "cash")):
        result["financing"] = "cash"
    elif any(x in value for x in ("ипотек", "mortgage")):
        result["financing"] = "mortgage"

    if any(x in value for x in ("регин", "человек", "менеджер", "позвоните", "human", "agent")):
        result["explicit_human_request"] = True

    if any(x in value for x in ("просмотр", "viewing", "посмотреть")):
        if any(x in value for x in ("недел", "week", "завтра", "сегодня", "today", "soon")):
            result["viewing_within_7_days"] = True

    return result


def _extract_budget(value: str) -> tuple[float, float] | None:
    candidates: list[tuple[float, int]] = []
    for match in re.finditer(
        r"(\d[\d\s.,]*)\s*(k|m|млн|million|тыс|thousand)?", value
    ):
        start, end = match.span()
        after = value[end : end + 24]
        before = value[max(0, start - 24) : start]
        if re.match(
            r"\s*-?\s*(комнат|спаль|bedroom|bath|garage|parking|m2|m²|sqm)",
            after,
        ):
            continue
        raw = match.group(1).replace(" ", "").replace("\u00a0", "").strip(".,")
        if not raw:
            continue
        if "," in raw and "." in raw:
            raw = raw.replace(",", "")
        elif raw.count(",") == 1:
            parts = raw.split(",")
            raw = raw.replace(",", "") if len(parts[1]) == 3 and len(parts[0]) > 1 else raw.replace(",", ".")
        else:
            raw = raw.replace(",", "")
        try:
            number = float(raw)
        except ValueError:
            continue
        suffix = (match.group(2) or "").lower()
        if suffix in ("k", "тыс", "thousand"):
            number *= 1_000
        elif suffix in ("m", "млн", "million"):
            number *= 1_000_000
        score = 0
        if suffix:
            score += 2
        if re.search(r"aed|zar|usd|eur|rub|дирхам|рэнд|ранд|доллар|евро|руб", after + before):
            score += 2
        if any(
            word in before
            for word in ("бюджет", "budget", "price", "цена", "стоит", "до ", "under", "около")
        ):
            score += 2
        candidates.append((number, score))
    if not candidates:
        return None
    best_score = max(score for _, score in candidates)
    best = [number for number, score in candidates if score == best_score]
    number = max(best)
    return number, number


def _parse_json(content: str) -> dict[str, Any] | None:
    content = content.strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?", "", content).strip()
        content = re.sub(r"```$", "", content).strip()
    start = content.find("{")
    end = content.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        data = json.loads(content[start : end + 1])
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def extract_slots(text: str, known_slots: dict[str, Any], language: str) -> dict[str, Any]:
    fallback = _regex_extract(text)
    settings = get_settings()
    if settings.ai_provider != "openrouter" or not settings.openrouter_key:
        return fallback

    prompt = (
        f"Client language: {language}\n"
        f"Known slots: {json.dumps(known_slots, ensure_ascii=False)}\n"
        f"Latest client message: {text}\n"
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
                    {"role": "system", "content": EXTRACTION_SYSTEM},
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
        # Fill missing keys from the deterministic fallback.
        for key, value in fallback.items():
            if parsed.get(key) in (None, "", UNKNOWN):
                parsed[key] = value
        return parsed
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        logger.warning(
            "slot_extraction_failed",
            extra={"error_code": type(exc).__name__},
        )
        return fallback
