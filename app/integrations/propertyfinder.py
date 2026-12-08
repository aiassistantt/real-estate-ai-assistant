"""PropertyFinder live search through an Apify actor.

Direct HTTP requests to PropertyFinder search pages are blocked (CloudFront
202/403), so Dubai searches go through a configurable Apify actor. The actor
receives a public PropertyFinder search URL and returns listing items.
"""

from __future__ import annotations

import logging
import os
import re

from app.domain.listings import matches_listing
from app.integrations.apify import ApifyClient, ApifyError, normalize_item

logger = logging.getLogger(__name__)

DEFAULT_ACTOR = "gDdqCZ03A7fswRbCa"
MAX_ITEMS = 50


class PropertyFinderError(Exception):
    def __init__(self, code: str, *, status_code: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def _raise_for_actor_error(items: list[dict]) -> None:
    messages = [
        str(item.get("message") or item.get("error") or "").strip()
        for item in items
        if isinstance(item, dict)
        and (item.get("message") or item.get("error"))
        and not any(item.get(key) for key in ("url", "share_url", "sourceUrl"))
    ]
    if not messages:
        return
    text = " ".join(messages).lower()
    if "rate limit" in text or "limit reached" in text:
        raise PropertyFinderError("rate_limit")
    raise PropertyFinderError("actor_error")


def build_search_url(criteria: dict) -> str | None:
    if criteria.get("city") != "dubai":
        return None
    deal = criteria.get("deal_type")
    if deal not in ("rent", "buy"):
        return None

    property_type = criteria.get("property_type")
    if property_type in ("villa", "house"):
        type_id = 2
    elif property_type == "townhouse":
        type_id = 3
    elif property_type in (None, "apartment"):
        type_id = 1
    else:
        return None

    deal_id = 1 if deal == "buy" else 2
    return (
        "https://www.propertyfinder.ae/en/search"
        f"?c={deal_id}&l=1&t={type_id}"
    )


def _to_result(item: dict) -> dict | None:
    normalized = normalize_item(item)
    if normalized is None or not normalized.source_url:
        return None
    return {
        "title": normalized.title,
        "source_url": normalized.source_url,
        "city": normalized.city or "dubai",
        "deal_type": normalized.deal_type,
        "property_type": normalized.property_type,
        "price": normalized.price,
        "currency": normalized.currency,
        "bedrooms": normalized.bedrooms,
        "bathrooms": normalized.bathrooms,
        "area": normalized.size_value,
        "area_unit": normalized.size_unit,
        "furnished": normalized.furnished,
        "location": normalized.location,
        "image_urls": normalized.image_urls,
        "image_url": normalized.image_urls[0] if normalized.image_urls else None,
        "price_period": "year" if normalized.deal_type == "rent" else "total",
        "source": "PropertyFinder",
    }


def search_propertyfinder(
    criteria: dict, limit: int = 20, *, apply_filters: bool = True
) -> list[dict]:
    url = build_search_url(criteria)
    if not url:
        return []

    token = os.getenv("APIFY_API_TOKEN", "").strip()
    if not token:
        logger.warning("propertyfinder_apify_token_missing")
        raise PropertyFinderError("token_missing")

    actor = os.getenv("APIFY_PROPERTYFINDER_ACTOR", DEFAULT_ACTOR).strip()
    max_items = max(10, min(MAX_ITEMS, limit * 2))
    client = ApifyClient(token)
    try:
        items = client.run_actor(
            actor,
            {"startUrl": url, "maxItems": max_items},
            limit=max_items,
            timeout_seconds=300,
        )
    except ApifyError as exc:
        logger.warning(
            "propertyfinder_apify_failed",
            extra={"error_code": exc.code, "status_code": exc.status_code},
        )
        raise PropertyFinderError(exc.code, status_code=exc.status_code) from exc
    finally:
        client.close()

    _raise_for_actor_error(items)
    areas = [str(area).strip().lower() for area in criteria.get("areas") or [] if str(area).strip()]
    results: list[dict] = []
    seen: set[str] = set()
    for item in items:
        result = _to_result(item)
        if result is None or result["source_url"] in seen:
            continue
        seen.add(result["source_url"])
        if apply_filters and areas and not any(
            area in f"{result.get('location') or ''} {result.get('title') or ''}".lower()
            for area in areas
        ):
            continue
        if apply_filters and not matches_listing(
            {
                "city": result["city"],
                "deal_type": result["deal_type"],
                "property_type": result["property_type"],
                "price": result["price"],
                "currency": result["currency"],
                "bedrooms": result["bedrooms"],
                "furnished": result["furnished"],
            },
            {
                "city": criteria.get("city"),
                "deal_type": criteria.get("deal_type"),
                "property_type": criteria.get("property_type"),
                "bedrooms": criteria.get("bedrooms"),
                "budget_max": criteria.get("budget_max"),
                "currency": criteria.get("currency"),
                "furnished": criteria.get("furnished"),
            },
        ):
            continue
        results.append(result)
        if len(results) >= limit:
            break
    return results
