"""Property24 live search adapter.

Only public category/listing pages are fetched. Robots.txt allows listing
pages; we do not use advanced-search endpoints, proxies or anti-bot bypasses.
"""

from __future__ import annotations

import logging
import re
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from app.domain.listings import matches_listing

logger = logging.getLogger(__name__)

BASE_URL = "https://www.property24.com"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
)


def build_search_url(criteria: dict) -> str | None:
    if criteria.get("city") != "cape_town":
        return None
    deal = criteria.get("deal_type")
    if deal not in ("rent", "buy"):
        return None

    areas = [str(area).lower() for area in criteria.get("areas") or []]
    if deal == "buy":
        if any("crofters" in area for area in areas):
            return f"{BASE_URL}/for-sale/crofters-valley/noordhoek/western-cape/9083"
        if any("noordhoek" in area for area in areas):
            return f"{BASE_URL}/for-sale/noordhoek/western-cape/479"
        return f"{BASE_URL}/for-sale/western-cape/9"
    if any("crofters" in area for area in areas):
        return f"{BASE_URL}/to-rent/crofters-valley/noordhoek/western-cape/9083"
    if any("noordhoek" in area for area in areas):
        return f"{BASE_URL}/to-rent/noordhoek/western-cape/479"
    return f"{BASE_URL}/to-rent/western-cape/9"


def _parse_price(text: str | None) -> float | None:
    if not text:
        return None
    match = re.search(r"R\s*([\d\s\u00a0]+)", text)
    if not match:
        return None
    digits = re.sub(r"\D", "", match.group(1))
    return float(digits) if digits else None


def _property_type(title: str) -> str | None:
    value = title.lower()
    if "townhouse" in value:
        return "townhouse"
    if "apartment" in value or "flat" in value:
        return "apartment"
    if "villa" in value:
        return "villa"
    if "house" in value:
        return "house"
    if "farm" in value:
        return "farm"
    if "land" in value or "plot" in value:
        return "land"
    return None


def _bedrooms(title: str) -> int | None:
    match = re.search(r"(\d+)\s*bedroom", title, re.I)
    return int(match.group(1)) if match else None


def parse_cards(
    html: str, *, deal_type: str, limit: int = 20
) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    tiles = soup.select("div.p24_regularTile") or soup.select("div.js_resultTile")
    results: list[dict] = []
    seen: set[str] = set()

    for tile in tiles:
        href = None
        for anchor in tile.select("a[href]"):
            candidate = anchor.get("href", "")
            if re.search(r"/\d{5,}$", candidate):
                href = candidate
                break
        if not href or href in seen:
            continue
        seen.add(href)

        title_el = tile.select_one(".p24_title")
        price_el = tile.select_one(".p24_price")
        location_el = tile.select_one(".p24_location")
        title = title_el.get_text(" ", strip=True) if title_el else ""
        if not title:
            continue
        price = _parse_price(price_el.get_text(" ", strip=True) if price_el else None)
        location = location_el.get_text(" ", strip=True) if location_el else ""
        feature_texts = [
            element.get_text(" ", strip=True)
            for element in tile.select(".p24_icons .p24_featureDetails")
        ]
        bathrooms = None
        if len(feature_texts) > 1 and feature_texts[1].isdigit():
            bathrooms = int(feature_texts[1])
        area = None
        area_unit = None
        size_el = tile.select_one(".p24_size")
        area_text = (
            size_el.get_text(" ", strip=True)
            if size_el
            else feature_texts[2] if len(feature_texts) > 2 else ""
        )
        if area_text:
            area_match = re.search(
                r"([\d\s\u00a0.,]+)\s*(m²|m2|sqm|ha|hectare)",
                area_text,
                re.I,
            )
            if area_match:
                digits = re.sub(r"\D", "", area_match.group(1))
                if digits:
                    area = float(digits)
                unit = area_match.group(2).lower()
                area_unit = "m²" if unit in ("m²", "m2", "sqm") else "ha"
        img_el = (
            tile.select_one("img.js_P24_listingImage")
            or tile.select_one('img[itemprop="image"]')
            or tile.select_one("img")
        )
        image_url = None
        if img_el:
            for attr in (
                "src",
                "data-src",
                "lazy-src",
                "data-lazy-src",
                "data-original",
            ):
                value = img_el.get(attr)
                if not isinstance(value, str) or not value.startswith(
                    ("http://", "https://", "/")
                ):
                    continue
                lowered = value.lower()
                if any(
                    marker in lowered
                    for marker in ("blank.gif", "spacer", "placeholder", "/content/")
                ):
                    continue
                image_url = urljoin(BASE_URL, value)
                break
        lower = f"{title} {location}".lower()
        furnished = None
        if "unfurnished" in lower or "без мебели" in lower:
            furnished = False
        elif "furnished" in lower or "с мебелью" in lower:
            furnished = True

        results.append(
            {
                "title": title,
                "source_url": urljoin(BASE_URL, href),
                "city": "cape_town",
                "deal_type": deal_type,
                "property_type": _property_type(title),
                "price": price,
                "currency": "ZAR",
                "bedrooms": _bedrooms(title),
                "bathrooms": bathrooms,
                "area": area,
                "area_unit": area_unit,
                "furnished": furnished,
                "location": location,
                "image_url": image_url,
                "image_urls": [image_url] if image_url else [],
                "price_period": "month" if deal_type == "rent" else "total",
                "source": "Property24",
            }
        )
        if len(results) >= limit:
            break
    return results


def _search_urls(criteria: dict) -> list[str]:
    primary = build_search_url(criteria)
    if not primary:
        return []
    urls = [primary]
    if criteria.get("areas"):
        return urls
    if criteria.get("deal_type") == "buy":
        urls.extend(
            [
                f"{BASE_URL}/for-sale/noordhoek/western-cape/479",
                f"{BASE_URL}/for-sale/crofters-valley/noordhoek/western-cape/9083",
            ]
        )
    elif criteria.get("deal_type") == "rent":
        urls.extend(
            [
                f"{BASE_URL}/to-rent/noordhoek/western-cape/479",
                f"{BASE_URL}/to-rent/crofters-valley/noordhoek/western-cape/9083",
            ]
        )
    return list(dict.fromkeys(urls))


def search_property24(
    criteria: dict, limit: int = 20, *, apply_filters: bool = True
) -> list[dict]:
    urls = _search_urls(criteria)
    if not urls:
        return []

    cards: list[dict] = []
    seen: set[str] = set()
    for url in urls:
        try:
            response = httpx.get(
                url,
                headers={"User-Agent": USER_AGENT},
                timeout=25,
                follow_redirects=True,
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "property24_fetch_failed", extra={"error_code": type(exc).__name__}
            )
            continue
        if response.status_code != 200:
            logger.warning(
                "property24_http_error", extra={"status_code": response.status_code}
            )
            continue
        for card in parse_cards(
            response.text, deal_type=criteria["deal_type"], limit=limit * 2
        ):
            if card["source_url"] not in seen:
                seen.add(card["source_url"])
                cards.append(card)
        if len(cards) >= limit * 2:
            break

    areas = [str(area).strip().lower() for area in criteria.get("areas") or [] if str(area).strip()]
    if apply_filters and areas:
        cards = [
            card
            for card in cards
            if any(
                area in f"{card.get('location') or ''} {card.get('title') or ''}".lower()
                for area in areas
            )
        ]
    if not apply_filters:
        return cards[:limit]

    filtered = [
        card
        for card in cards
        if matches_listing(
            {
                "city": card["city"],
                "deal_type": card["deal_type"],
                "property_type": card["property_type"],
                "price": card["price"],
                "currency": card["currency"],
                "bedrooms": card["bedrooms"],
                "furnished": card["furnished"],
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
        )
    ]
    return filtered[:limit]
