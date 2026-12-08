"""Search over structured listing metadata stored in the knowledge base."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import KnowledgeDocument


def matches_listing(extra: dict[str, Any], criteria: dict[str, Any]) -> bool:
    if not extra:
        return False
    if criteria.get("city") and extra.get("city") != criteria["city"]:
        return False
    if criteria.get("deal_type") and extra.get("deal_type") != criteria["deal_type"]:
        return False
    if (
        criteria.get("property_type")
        and extra.get("property_type") != criteria["property_type"]
    ):
        return False
    bedrooms = criteria.get("bedrooms")
    if bedrooms is not None:
        value = extra.get("bedrooms")
        if value is None or int(value) < int(bedrooms):
            return False
    furnished = criteria.get("furnished")
    if furnished is not None and extra.get("furnished") is not furnished:
        return False

    budget = criteria.get("budget_max")
    currency = criteria.get("currency")
    if budget is not None:
        price = extra.get("price")
        if price is None:
            return False
        if currency and extra.get("currency") != currency:
            return False
        try:
            if float(price) > float(budget):
                return False
        except (TypeError, ValueError):
            return False

    return True


def search_known_listings(
    session: Session,
    *,
    city: str | None,
    deal_type: str | None,
    property_type: str | None = None,
    bedrooms: int | None = None,
    budget_max: float | None = None,
    currency: str | None = None,
    furnished: bool | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    if not city or not deal_type:
        return []

    criteria = {
        "city": city,
        "deal_type": deal_type,
        "property_type": property_type,
        "bedrooms": bedrooms,
        "budget_max": budget_max,
        "currency": currency,
        "furnished": furnished,
    }
    now = datetime.now().astimezone()
    documents = session.scalars(
        select(KnowledgeDocument).where(
            KnowledgeDocument.doc_type == "listing",
            (KnowledgeDocument.valid_until.is_(None))
            | (KnowledgeDocument.valid_until > now),
        )
    ).all()

    matches = []
    for document in documents:
        extra = document.extra or {}
        if not matches_listing(extra, criteria):
            continue
        matches.append(
            {
                "title": document.title,
                "source_url": document.source_url,
                "city": extra.get("city"),
                "deal_type": extra.get("deal_type"),
                "property_type": extra.get("property_type"),
                "price": extra.get("price"),
                "currency": extra.get("currency"),
                "bedrooms": extra.get("bedrooms"),
                "bathrooms": extra.get("bathrooms"),
                "area": extra.get("area"),
                "area_unit": extra.get("area_unit"),
                "furnished": extra.get("furnished"),
                "location": extra.get("location"),
                "image_urls": extra.get("image_urls") or [],
                "image_url": extra.get("image_url")
                or ((extra.get("image_urls") or [None])[0]),
            }
        )

    matches.sort(key=lambda item: item.get("price") or 0)
    return matches[:limit]


def _price(value: Any, currency: str | None) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "price on request"
    formatted = f"{number:,.0f}".replace(",", " ")
    return f"{formatted} {currency or ''}".strip()


def _city_label(city: str | None) -> str:
    return {"dubai": "Dubai", "cape_town": "Cape Town"}.get(city or "", city or "")


def format_listing_matches(
    matches: list[dict[str, Any]], language: str = "en"
) -> str | None:
    if not matches:
        return None
    if language == "ru":
        header = (
            f"Нашёл {len(matches)} внешних вариантов в проверенной базе. "
            "Цена и доступность требуют подтверждения:"
        )
    else:
        header = (
            f"I found {len(matches)} external options in the verified knowledge base. "
            "Price and availability require confirmation:"
        )

    lines = [header]
    for index, item in enumerate(matches, 1):
        bits = [_city_label(item.get("city"))]
        if item.get("bedrooms") is not None:
            bits.append(f"{item['bedrooms']}BR")
        if item.get("property_type"):
            bits.append(str(item["property_type"]))
        price = _price(item.get("price"), item.get("currency"))
        lines.append(
            f"{index}. {item.get('title')} — {', '.join(bits)} — {price} — "
            f"{item.get('source_url')}"
        )
    return "\n".join(lines)
