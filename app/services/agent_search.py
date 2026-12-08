"""Agent-facing property search with criteria memory."""

from __future__ import annotations

import copy
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.listings import matches_listing, search_known_listings
from app.domain.search_criteria import (
    criteria_summary,
    extract_search_criteria,
    merge_criteria,
    missing_fields,
    question_for_missing,
)
from app.integrations.property24 import search_property24
from app.integrations.propertyfinder import PropertyFinderError, search_propertyfinder
from app.models import AgentSearchSession

logger = logging.getLogger(__name__)

PAGE_SIZE = 2
MAX_EXACT_RESULTS = 12
MAX_SIMILAR_RESULTS = 8


@dataclass
class AgentPage:
    text: str
    items: list[dict[str, Any]] = field(default_factory=list)
    start: int = 0
    total: int = 0
    exact_count: int = 0
    has_more: bool = False
    search_id: str | None = None

    def __str__(self) -> str:
        return self.text


_PF_CACHE: dict[tuple[Any, ...], tuple[float, list[dict[str, Any]]]] = {}
_PF_CACHE_TTL_SECONDS = 6 * 60 * 60


def _cached_propertyfinder(broad: dict[str, Any]) -> list[dict[str, Any]]:
    key = (broad.get("city"), broad.get("deal_type"), broad.get("property_type"))
    now = time.monotonic()
    cached = _PF_CACHE.get(key)
    if cached and now - cached[0] < _PF_CACHE_TTL_SECONDS:
        return copy.deepcopy(cached[1])
    items = search_propertyfinder(broad, limit=30, apply_filters=False)
    _PF_CACHE[key] = (now, copy.deepcopy(items))
    return items


def _source_error_message(code: str, language: str) -> str:
    if code == "rate_limit":
        if language == "ru":
            return (
                "Сейчас не получается получить свежие варианты по Дубаю. "
                "Попробуйте позже или посмотрите Кейптаун."
            )
        return (
            "I can't get fresh Dubai options right now. "
            "Please try later or look at Cape Town."
        )
    if code == "token_missing":
        if language == "ru":
            return "Поиск по Дубаю временно недоступен. Попробуйте позже."
        return "Dubai search is temporarily unavailable. Please try later."
    if language == "ru":
        return "Сайт с вариантами в Дубае сейчас не отвечает. Попробуйте ещё раз позже."
    return "The Dubai property source is not responding right now. Please try again later."


def _source_error_note(code: str, language: str) -> str:
    if code == "rate_limit":
        if language == "ru":
            return "Свежие варианты по Дубаю сейчас недоступны. Показываю то, что уже есть."
        return "Fresh Dubai options are unavailable right now. Showing what we already have."
    if language == "ru":
        return "Сайт с вариантами в Дубае сейчас недоступен. Показываю то, что уже есть."
    return "The Dubai property source is unavailable right now. Showing what we already have."

_TYPE_LABEL = {
    "apartment": ("квартира", "apartment"),
    "villa": ("вилла", "villa"),
    "townhouse": ("таунхаус", "townhouse"),
    "house": ("дом", "house"),
    "office": ("офис", "office"),
    "land": ("участок", "land"),
}


def _load(session: Session, chat_id: str) -> dict[str, Any]:
    row = session.scalar(
        select(AgentSearchSession).where(AgentSearchSession.chat_id == chat_id)
    )
    return dict(row.criteria or {}) if row else {}


def reset_agent_session(session: Session, chat_id: str) -> None:
    row = session.scalar(
        select(AgentSearchSession).where(AgentSearchSession.chat_id == chat_id)
    )
    if row is not None:
        session.delete(row)
        session.commit()


def _save_results(
    session: Session, chat_id: str, items: list[dict[str, Any]]
) -> None:
    row = session.scalar(
        select(AgentSearchSession).where(AgentSearchSession.chat_id == chat_id)
    )
    if row is not None:
        search_id = uuid.uuid4().hex
        row.last_results = [{**item, "_search_id": search_id} for item in items]
        row.last_shown = 0
        session.commit()


def get_last_results(session: Session, chat_id: str) -> list[dict[str, Any]]:
    row = session.scalar(
        select(AgentSearchSession).where(AgentSearchSession.chat_id == chat_id)
    )
    return list(row.last_results or []) if row else []


def _save(session: Session, chat_id: str, criteria: dict[str, Any]) -> None:
    row = session.scalar(
        select(AgentSearchSession).where(AgentSearchSession.chat_id == chat_id)
    )
    if row is None:
        row = AgentSearchSession(chat_id=chat_id, criteria=criteria)
        session.add(row)
    else:
        row.criteria = criteria
    session.commit()


def _price_label(item: dict[str, Any], language: str) -> str:
    price = item.get("price")
    if price is None:
        return "цена по запросу" if language == "ru" else "price on request"
    try:
        value = f"{float(price):,.0f}".replace(",", " ")
    except (TypeError, ValueError):
        return str(price)
    currency = item.get("currency") or ""
    period = ""
    if item.get("deal_type") == "rent":
        if item.get("price_period") == "month":
            period = " в месяц" if language == "ru" else " per month"
        else:
            period = " в год" if language == "ru" else " per year"
    return f"{value} {currency}{period}".strip()


def _area_matches(item: dict[str, Any], areas: list[str] | None) -> bool:
    if not areas:
        return True
    text = f"{item.get('location') or ''} {item.get('title') or ''}".lower()
    return any(str(area).strip().lower() in text for area in areas if str(area).strip())


def _exact_match(item: dict[str, Any], criteria: dict[str, Any]) -> bool:
    if not _area_matches(item, criteria.get("areas")):
        return False
    if criteria.get("bedrooms") is not None:
        if item.get("bedrooms") is None:
            return False
        try:
            if int(item["bedrooms"]) != int(criteria["bedrooms"]):
                return False
        except (TypeError, ValueError):
            return False
    return matches_listing(item, criteria)


def _relaxed_criteria(criteria: dict[str, Any]) -> dict[str, Any]:
    relaxed = dict(criteria)
    budget = relaxed.get("budget_max")
    if budget is not None:
        relaxed["budget_max"] = float(budget) * 1.25
    relaxed["budget_min"] = None
    bedrooms = relaxed.get("bedrooms")
    if bedrooms is not None:
        relaxed["bedrooms"] = max(1, int(bedrooms) - 1)
    relaxed["furnished"] = None
    relaxed["areas"] = []
    return relaxed


def _distance(item: dict[str, Any], criteria: dict[str, Any]) -> float:
    score = 0.0
    budget = criteria.get("budget_max")
    price = item.get("price")
    if budget and price:
        try:
            score += abs(float(price) - float(budget)) / max(float(budget), 1)
        except (TypeError, ValueError):
            pass
    bedrooms = criteria.get("bedrooms")
    item_bedrooms = item.get("bedrooms")
    if bedrooms is not None and item_bedrooms is not None:
        try:
            score += abs(int(item_bedrooms) - int(bedrooms)) * 0.2
        except (TypeError, ValueError):
            pass
    if _area_matches(item, criteria.get("areas")):
        score -= 0.3
    return score


def _type_label(value: str | None, language: str) -> str:
    ru, en = _TYPE_LABEL.get(value or "", (value or "", value or ""))
    return ru if language == "ru" else en


def _ru_plural(number: int, one: str, few: str, many: str) -> str:
    if number % 10 == 1 and number % 100 != 11:
        return one
    if 2 <= number % 10 <= 4 and not 12 <= number % 100 <= 14:
        return few
    return many


def _description(item: dict[str, Any], language: str) -> str:
    parts: list[str] = []
    if item.get("bedrooms") is not None:
        bedrooms = int(item["bedrooms"])
        parts.append(
            f"{bedrooms} {_ru_plural(bedrooms, 'спальня', 'спальни', 'спален')}"
            if language == "ru"
            else f"{bedrooms} bedrooms"
        )
    if item.get("bathrooms") is not None:
        bathrooms = int(item["bathrooms"])
        parts.append(
            f"{bathrooms} {_ru_plural(bathrooms, 'санузел', 'санузла', 'санузлов')}"
            if language == "ru"
            else f"{bathrooms} baths"
        )
    if item.get("area") is not None:
        unit = item.get("area_unit") or ""
        parts.append(f"{item['area']:g} {unit}".strip())
    if item.get("furnished") is True:
        parts.append("с мебелью" if language == "ru" else "furnished")
    elif item.get("furnished") is False:
        parts.append("без мебели" if language == "ru" else "unfurnished")
    amenities = [
        str(value)
        for value in (item.get("amenities") or [])[:3]
        if str(value).strip()
    ]
    if amenities:
        parts.append(
            ("есть " if language == "ru" else "with ") + ", ".join(amenities)
        )
    return ", ".join(parts)


def _headline(item: dict[str, Any], language: str) -> str:
    property_type = _type_label(item.get("property_type"), language)
    label = property_type.capitalize() if property_type else (
        "Объект" if language == "ru" else "Property"
    )
    location = item.get("location") or item.get("city")
    if location:
        preposition = "в" if language == "ru" else "in"
        return f"{label} {preposition} {location}"
    return str(item.get("title") or label)


def format_listing_caption(item: dict[str, Any], language: str) -> str:
    lines = [_headline(item, language)]
    description = _description(item, language)
    if description:
        lines.append(description)
    lines.append(_price_label(item, language))
    if item.get("source_url"):
        lines.append(
            ("Открыть: " if language == "ru" else "Open: ")
            + str(item["source_url"])
        )
    return "\n".join(lines)


def _format_item(
    item: dict[str, Any], index: int, language: str
) -> list[str]:
    description = _description(item, language)
    summary = description
    price = _price_label(item, language)
    if summary:
        summary = f"{summary} · {price}"
    else:
        summary = price
    lines = [f"{index}. {_headline(item, language)}", "   " + summary]
    lines.append(
        ("   Открыть: " if language == "ru" else "   Open: ")
        + str(item.get("source_url"))
    )
    return lines


def _format_list(
    items: list[dict[str, Any]], language: str, start: int = 1
) -> list[str]:
    lines: list[str] = []
    for index, item in enumerate(items, start):
        lines.extend(_format_item(item, index, language))
    return lines



def _suggest_relaxations(
    criteria: dict[str, Any],
    candidates: list[dict[str, Any]],
    exact: list[dict[str, Any]],
    similar: list[dict[str, Any]],
    language: str,
) -> list[str]:
    if exact:
        return []
    items = similar or candidates
    if not items:
        return []

    suggestions: list[str] = []
    budget = criteria.get("budget_max")
    priced = [
        item
        for item in items
        if isinstance(item.get("price"), (int, float))
    ]
    if budget and priced:
        cheapest = min(priced, key=lambda item: item["price"])
        try:
            if float(cheapest["price"]) > float(budget) * 1.01:
                if language == "ru":
                    suggestions.append(
                        "Поднять бюджет до ~"
                        + _price_label(cheapest, language)
                        + "."
                    )
                else:
                    suggestions.append(
                        "Raise the budget to about "
                        + _price_label(cheapest, language)
                        + "."
                    )
        except (TypeError, ValueError):
            pass

    bedrooms = criteria.get("bedrooms")
    available = [
        int(item["bedrooms"])
        for item in items
        if item.get("bedrooms") is not None
    ]
    if bedrooms is not None and available and max(available) < int(bedrooms):
        if language == "ru":
            suggestions.append(f"Снизить спальни до {max(available)}.")
        else:
            suggestions.append(f"Reduce bedrooms to {max(available)}.")

    areas = criteria.get("areas") or []
    if areas and not any(_area_matches(item, areas) for item in items):
        locations = []
        for item in items:
            location = item.get("location")
            if location and str(location) not in locations:
                locations.append(str(location))
        if language == "ru":
            extra = f": ближайшие в {', '.join(locations[:2])}" if locations else ""
            suggestions.append(f"Расширить район{extra}.")
        else:
            extra = f": closest in {', '.join(locations[:2])}" if locations else ""
            suggestions.append(f"Expand the area{extra}.")

    furnished = criteria.get("furnished")
    if furnished is True and not any(item.get("furnished") is True for item in items):
        if language == "ru":
            suggestions.append("Искать без мебели: подходящих с мебелью сейчас нет.")
        else:
            suggestions.append("Search without furniture: there are no furnished matches right now.")
    elif furnished is False and not any(item.get("furnished") is False for item in items):
        if language == "ru":
            suggestions.append("Искать с мебелью или без уточнения.")
        else:
            suggestions.append("Search with furniture or without this preference.")

    requested_type = criteria.get("property_type")
    if requested_type and items and all(
        item.get("property_type") != requested_type for item in items
    ):
        other_types = []
        for item in items:
            value = item.get("property_type")
            if value and value != requested_type and value not in other_types:
                other_types.append(value)
        if other_types:
            labels = ", ".join(_type_label(value, language) for value in other_types[:2])
            if language == "ru":
                suggestions.append(f"Такого типа сейчас нет, но есть: {labels}.")
            else:
                suggestions.append(f"No options of this type, but there are: {labels}.")

    if not suggestions and items:
        if language == "ru":
            suggestions.append(
                "Можно изменить район, мебель или количество спален."
            )
        else:
            suggestions.append(
                "You can change the area, furnishing or bedroom count."
            )
    return suggestions[:3]


def _format_page_text(
    criteria: dict[str, Any],
    items: list[dict[str, Any]],
    *,
    start: int,
    end: int,
    total: int,
    exact_count: int,
    language: str,
    has_more: bool,
    suggestions: list[str] | None = None,
) -> str:
    exact_page = start < exact_count
    similarity_total = total - exact_count
    if exact_page:
        if exact_count == 1:
            header = "Подходящий вариант" if language == "ru" else "Matching option"
        else:
            header = (
                f"Подходящие варианты: {start + 1}–{end} из {exact_count}"
                if language == "ru"
                else f"Matching options: {start + 1}–{end} of {exact_count}"
            )
    else:
        similar_start = start - exact_count + 1
        similar_end = end - exact_count
        if similarity_total == 1:
            header = "Похожий вариант" if language == "ru" else "Similar option"
        else:
            header = (
                f"Похожие варианты: {start + 1}–{end} из {total}"
                if language == "ru"
                else f"Similar options: {start + 1}–{end} of {total}"
            )

    lines = []
    if start == 0:
        lines.append(f"Ищу: {criteria_summary(criteria, language)}.")
    lines.append(header)
    lines.extend(_format_list(items, language, start + 1))
    if has_more:
        lines.append(
            "Есть ещё. Напишите «ещё» или нажмите «Ещё варианты»."
            if language == "ru"
            else "There are more. Write ‘more’ or tap ‘More options’."
        )
    else:
        lines.append(
            "Больше вариантов пока нет."
            if language == "ru"
            else "No more options right now."
        )
    if start == 0:
        if language == "ru":
            lines.append("Цены и наличие лучше уточнить перед просмотром.")
        else:
            lines.append("Please confirm prices and availability before viewing.")

    if suggestions:
        header = "Что можно изменить:" if language == "ru" else "What can be changed:"
        lines.append("\n" + header)
        lines.extend("• " + suggestion for suggestion in suggestions)
    return "\n".join(lines)


def _render_page(
    session: Session,
    row: AgentSearchSession,
    criteria: dict[str, Any],
    stored: list[dict[str, Any]],
    start: int,
    language: str,
    suggestions: list[str] | None = None,
) -> AgentPage:
    total = len(stored)
    exact_count = sum(1 for item in stored if item.get("_match") == "exact")
    search_id = stored[0].get("_search_id") if stored else None
    if total == 0:
        return AgentPage(
            text=(
                "Пока нет вариантов. Можно изменить бюджет, спальни или район."
                if language == "ru"
                else "No options yet. You can change the budget, bedrooms or area."
            ),
            total=0,
            exact_count=0,
        )
    if start >= total:
        return AgentPage(
            text=(
                "Больше вариантов пока нет. Можно изменить бюджет, спальни или район."
                if language == "ru"
                else "No more options right now. You can change the budget, bedrooms or area."
            ),
            start=start,
            total=total,
            exact_count=exact_count,
            search_id=search_id,
        )

    if start < exact_count:
        end = min(start + PAGE_SIZE, exact_count)
    else:
        end = min(start + PAGE_SIZE, total)
    page_items = stored[start:end]
    row.last_shown = end
    session.commit()

    text = _format_page_text(
        criteria,
        page_items,
        start=start,
        end=end,
        total=total,
        exact_count=exact_count,
        language=language,
        has_more=end < total,
        suggestions=suggestions,
    )
    return AgentPage(
        text=text,
        items=page_items,
        start=start,
        total=total,
        exact_count=exact_count,
        has_more=end < total,
        search_id=search_id,
    )


def load_more_agent_results(
    session: Session, *, chat_id: str, language: str
) -> AgentPage:
    row = session.scalar(
        select(AgentSearchSession).where(AgentSearchSession.chat_id == chat_id)
    )
    if row is None or not row.last_results:
        return AgentPage(
            text=(
                "Пока нечего показывать. Сначала напишите, что ищем."
                if language == "ru"
                else "Nothing to show yet. Tell me what you are looking for."
            )
        )
    return _render_page(
        session,
        row,
        dict(row.criteria or {}),
        list(row.last_results or []),
        int(row.last_shown or 0),
        language,
    )

def format_agent_results(
    criteria: dict[str, Any],
    results: list[dict[str, Any]],
    language: str,
    similar: list[dict[str, Any]] | None = None,
) -> str:
    similar = similar or []
    if not results and not similar:
        if language == "ru":
            return (
                f"Ищу: {criteria_summary(criteria, 'ru')}.\n"
                "Подходящих вариантов нет. Можно изменить бюджет, спальни или район."
            )
        return (
            f"Looking for: {criteria_summary(criteria, 'en')}.\n"
            "No matching options. You can change the budget, bedrooms or area."
        )

    lines = [f"Ищу: {criteria_summary(criteria, language)}."]
    if results:
        if language == "ru":
            lines.append(f"Подходящие варианты: {len(results)}")
        else:
            lines.append(f"Matching options: {len(results)}")
        lines.extend(_format_list(results, language))
    elif language == "ru":
        lines.append("Подходящих вариантов нет.")
    else:
        lines.append("No exact matches.")

    if similar:
        if language == "ru":
            label = "Похожие варианты"
            lines.append(f"\n{label}: {len(similar)}")
        else:
            label = "Similar options"
            lines.append(f"\n{label}: {len(similar)}")
        lines.extend(_format_list(similar, language, len(results) + 1))

    if language == "ru":
        lines.append("Цены и наличие лучше уточнить перед просмотром.")
    else:
        lines.append("Please confirm prices and availability before viewing.")
    return "\n".join(lines)


def _dedupe(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen_urls: set[str] = set()
    seen_fingerprints: set[tuple[Any, ...]] = set()
    unique: list[dict[str, Any]] = []
    for item in items:
        url = item.get("source_url")
        if not url or url in seen_urls:
            continue
        fingerprint = (
            item.get("source"),
            str(item.get("title") or "").strip().lower(),
            item.get("price"),
            item.get("bedrooms"),
            str(item.get("location") or "").strip().lower(),
        )
        if fingerprint in seen_fingerprints:
            continue
        seen_urls.add(url)
        seen_fingerprints.add(fingerprint)
        unique.append(item)
    return unique


def _candidates(
    session: Session, criteria: dict[str, Any]
) -> tuple[list[dict[str, Any]], str | None]:
    city = criteria.get("city")
    deal = criteria.get("deal_type")
    property_type = criteria.get("property_type")
    broad = {
        "city": city,
        "deal_type": deal,
        "property_type": property_type,
    }
    items: list[dict[str, Any]] = []
    source_error: str | None = None
    if city == "dubai":
        try:
            items.extend(_cached_propertyfinder(broad))
        except PropertyFinderError as exc:
            source_error = exc.code
    elif city == "cape_town":
        items.extend(
            search_property24(broad, limit=30, apply_filters=False)
        )

    local = search_known_listings(
        session,
        city=city,
        deal_type=deal,
        property_type=property_type,
        limit=30,
    )
    for item in local:
        item = dict(item)
        item["source"] = "KB"
        item["price_period"] = (
            "year" if item.get("deal_type") == "rent" else "total"
        )
        items.append(item)
    return _dedupe(items), source_error


def process_agent_message(
    session: Session, *, chat_id: str, text: str, language: str
) -> AgentPage:
    previous = _load(session, chat_id)
    _save_results(session, chat_id, [])
    extracted = extract_search_criteria(text, previous, language)
    criteria = merge_criteria(previous, extracted)
    city_changed = (
        extracted.get("city")
        and extracted.get("city") != previous.get("city")
        and not extracted.get("currency")
    )
    if city_changed or not criteria.get("currency"):
        if criteria.get("city") == "dubai":
            criteria["currency"] = "AED"
        elif criteria.get("city") == "cape_town":
            criteria["currency"] = "ZAR"
    _save(session, chat_id, criteria)

    missing = missing_fields(criteria)
    if missing:
        return AgentPage(text=question_for_missing(missing[0], language))

    city = criteria.get("city")
    currency = criteria.get("currency")
    if city == "dubai" and currency and currency != "AED":
        return AgentPage(
            text=(
                "Для Дубая бюджет указывается в AED. Напишите сумму в AED, пожалуйста."
                if language == "ru"
                else "For Dubai, please give the budget in AED."
            )
        )
    if city == "cape_town" and currency and currency != "ZAR":
        return AgentPage(
            text=(
                "Для Кейптауна бюджет указывается в ZAR. Напишите сумму в ZAR, пожалуйста."
                if language == "ru"
                else "For Cape Town, please give the budget in ZAR."
            )
        )

    candidates, source_error = _candidates(session, criteria)
    exact = [item for item in candidates if _exact_match(item, criteria)]
    exact.sort(key=lambda item: item.get("price") or 0)
    exact = exact[:MAX_EXACT_RESULTS]

    exact_urls = {item.get("source_url") for item in exact}
    relaxed = _relaxed_criteria(criteria)
    similar = [
        item
        for item in candidates
        if item.get("source_url") not in exact_urls
        and matches_listing(item, relaxed)
    ]
    if not exact and not similar:
        similar = [
            item
            for item in candidates
            if not criteria.get("property_type")
            or item.get("property_type") == criteria.get("property_type")
        ]
    similar = sorted(similar, key=lambda item: _distance(item, criteria))
    similar = similar[:MAX_SIMILAR_RESULTS]

    suggestions = _suggest_relaxations(
        criteria, candidates, exact, similar, language
    )
    logger.info(
        "agent_search_done",
        extra={
            "event_type": "agent_search",
            "candidates": len(candidates),
            "exact": len(exact),
            "similar": len(similar),
            "source_error": source_error,
        },
    )

    if source_error and not exact and not similar:
        _save_results(session, chat_id, [])
        return AgentPage(text=_source_error_message(source_error, language))

    if not exact and not similar:
        _save_results(session, chat_id, [])
        text = format_agent_results(criteria, [], language)
        if suggestions:
            header = "Что можно изменить:" if language == "ru" else "What can be changed:"
            text += "\n\n" + header + "\n" + "\n".join(
                "• " + suggestion for suggestion in suggestions
            )
        return AgentPage(text=text)

    stored = [
        {**item, "_match": "exact"} for item in exact
    ] + [
        {**item, "_match": "similar"} for item in similar
    ]
    _save_results(session, chat_id, stored)
    row = session.scalar(
        select(AgentSearchSession).where(AgentSearchSession.chat_id == chat_id)
    )
    if row is None:
        return AgentPage(text=_source_error_message("actor_error", language))
    page = _render_page(
        session,
        row,
        criteria,
        list(row.last_results or []),
        0,
        language,
        suggestions,
    )
    if source_error:
        page.text += "\n\n" + _source_error_note(source_error, language)
    return page
