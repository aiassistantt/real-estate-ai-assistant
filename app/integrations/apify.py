"""Apify dataset/actor import helpers.

The actor output schema varies, so normalization accepts common field names
and keeps only property facts. Broker/agent contacts and full descriptions are
deliberately dropped.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx

APIFY_API_BASE = "https://api.apify.com/v2"


class ApifyError(Exception):
    def __init__(self, code: str, *, status_code: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


@dataclass
class NormalizedListing:
    title: str
    source_url: str
    city: str | None = None
    deal_type: str | None = None
    property_type: str | None = None
    price: float | None = None
    currency: str | None = None
    bedrooms: int | None = None
    bathrooms: int | None = None
    size_value: float | None = None
    size_unit: str | None = None
    location: str | None = None
    reference: str | None = None
    amenities: list[str] = field(default_factory=list)
    furnished: bool | None = None
    image_urls: list[str] = field(default_factory=list)


def _get(item: dict[str, Any], *keys: str) -> Any:
    lowered = {str(k).lower(): v for k, v in item.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if value not in (None, "", [], {}):
            return value
    return None


def _to_float(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict):
        return _to_float(value.get("value") or value.get("amount") or value.get("price"))
    if isinstance(value, str):
        cleaned = re.sub(r"[^\d.,]", "", value)
        cleaned = cleaned.replace(",", "")
        try:
            return float(cleaned) if cleaned else None
        except ValueError:
            return None
    return None


def _to_int(value: Any) -> int | None:
    number = _to_float(value)
    return int(number) if number is not None else None


def _text(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("full_name") or value.get("name") or value.get("title")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _currency_from_text(value: str) -> str | None:
    upper = value.upper()
    for code in ("AED", "ZAR", "USD", "EUR", "RUB"):
        if code in upper:
            return code
    if "د.إ" in value or "ДИРХАМ" in upper:
        return "AED"
    if "РЭНД" in upper or "РАНД" in upper:
        return "ZAR"
    if "$" in value or "ДОЛЛАР" in upper:
        return "USD"
    if "€" in value or "ЕВРО" in upper:
        return "EUR"
    if "₽" in value or "РУБ" in upper:
        return "RUB"
    if re.search(r"\bR\s*\d", value):
        return "ZAR"
    return None


def _city_from_text(value: str) -> str | None:
    lowered = value.lower()
    if "dubai" in lowered or "jumeirah" in lowered or "al andalus" in lowered:
        return "dubai"
    if (
        "cape town" in lowered
        or "noordhoek" in lowered
        or "crofters" in lowered
        or "western cape" in lowered
    ):
        return "cape_town"
    return None


def _deal_from_text(value: str) -> str | None:
    lowered = value.lower()
    if any(x in lowered for x in ("rent", "to-rent", "for-rent", "аренд", "снять")):
        return "rent"
    if any(x in lowered for x in ("sale", "for-sale", "buy", "продаж", "купить")):
        return "buy"
    return None


def _property_type_from_text(value: str) -> str | None:
    lowered = value.lower()
    if "apartment" in lowered or "квартир" in lowered or "flat" in lowered:
        return "apartment"
    if "villa" in lowered or "вилл" in lowered:
        return "villa"
    if "townhouse" in lowered or "таунхаус" in lowered:
        return "townhouse"
    if "house" in lowered or "дом" in lowered:
        return "house"
    if "office" in lowered or "офис" in lowered:
        return "office"
    if "land" in lowered or "plot" in lowered or "участок" in lowered:
        return "land"
    return None



def _image_urls(item: dict[str, Any]) -> list[str]:
    raw = _get(item, "images", "photos", "imageUrls", "image_urls")
    urls: list[str] = []

    def add(value: Any) -> None:
        if isinstance(value, str):
            if value.startswith(("http://", "https://")):
                urls.append(value)
        elif isinstance(value, dict):
            for key in ("full", "large", "medium", "small", "url", "src"):
                add(value.get(key))
        elif isinstance(value, list):
            for entry in value:
                add(entry)

    if isinstance(raw, dict):
        property_images = raw.get("property")
        if property_images:
            add(property_images)
        else:
            add(raw)
    elif raw:
        add(raw)
    return list(dict.fromkeys(urls))

def normalize_item(item: dict[str, Any]) -> NormalizedListing | None:
    title = _text(_get(item, "title", "name", "headline", "propertyTitle"))
    source_url = _text(
        _get(
            item,
            "url",
            "sourceUrl",
            "source_url",
            "link",
            "detailUrl",
            "propertyUrl",
            "listingUrl",
            "share_url",
            "shareUrl",
        )
    )
    if not title or not source_url:
        return None

    price_raw = _get(item, "price", "priceValue", "price_value", "amount", "priceText")
    price = _to_float(price_raw)
    if isinstance(price_raw, dict):
        price = _to_float(price_raw)
    currency = _text(_get(item, "currency", "priceCurrency", "currencyCode"))
    currency = currency.upper() if currency else None
    if currency is None:
        currency = _currency_from_text(
            " ".join(
                part
                for part in (
                    str(price_raw) if price_raw is not None else "",
                    source_url,
                    title,
                )
                if part
            )
        )

    location = _text(
        _get(
            item,
            "location",
            "address",
            "fullLocation",
            "locationName",
            "community",
            "area",
        )
    )
    property_type = _text(
        _get(item, "propertyType", "property_type", "type", "category")
    )
    if property_type:
        property_type = property_type.lower()
    deal_type = _text(
        _get(item, "dealType", "deal_type", "purpose", "offeringType", "offering_type")
    )

    search_text = " ".join(
        part for part in (location or "", source_url, title, property_type or "") if part
    )
    city = _city_from_text(search_text)
    deal_type = deal_type.lower() if deal_type else _deal_from_text(search_text)
    if deal_type not in ("rent", "buy"):
        deal_type = _deal_from_text(search_text)
    if not property_type:
        property_type = _property_type_from_text(search_text)

    size_raw = _get(item, "size", "area", "builtUpArea", "sizeValue", "built_up_area")
    size_value = _to_float(size_raw)
    size_unit = None
    if isinstance(size_raw, dict):
        size_unit = _text(size_raw.get("unit") or size_raw.get("unitName"))
    elif isinstance(size_raw, str):
        match = re.search(r"(sq\s*ft|sqft|sqm|m²|m2)", size_raw, re.I)
        if match:
            size_unit = match.group(1).lower().replace(" ", "")

    furnished_raw = _get(item, "furnished", "is_furnished")
    furnished = None
    if isinstance(furnished_raw, bool):
        furnished = furnished_raw
    elif isinstance(furnished_raw, str):
        value = furnished_raw.strip().lower()
        if value in ("yes", "true", "1", "furnished", "с мебелью"):
            furnished = True
        elif value in ("no", "false", "0", "unfurnished", "без мебели"):
            furnished = False

    amenities_raw = _get(item, "amenities", "features")
    amenities: list[str] = []
    if isinstance(amenities_raw, list):
        for amenity in amenities_raw[:12]:
            if isinstance(amenity, dict):
                name = _text(amenity.get("name") or amenity.get("title"))
            else:
                name = _text(amenity)
            if name:
                amenities.append(name)
    elif isinstance(amenities_raw, str):
        amenities = [part.strip() for part in amenities_raw.split(",") if part.strip()][:12]

    reference = _text(
        _get(item, "reference", "listingId", "listing_id", "propertyId", "id")
    )

    return NormalizedListing(
        title=title,
        source_url=source_url,
        city=city,
        deal_type=deal_type,
        property_type=property_type,
        price=price,
        currency=currency,
        bedrooms=_to_int(_get(item, "bedrooms", "beds", "bedroomsValue")),
        bathrooms=_to_int(_get(item, "bathrooms", "baths", "bathroomsValue")),
        size_value=size_value,
        size_unit=size_unit,
        location=location,
        reference=reference,
        amenities=amenities,
        furnished=furnished,
        image_urls=_image_urls(item),
    )


def listing_content(listing: NormalizedListing) -> str:
    parts = [
        "External listing imported from a structured dataset. This is not the agency's own inventory.",
        f"Title: {listing.title}.",
    ]
    if listing.location:
        parts.append(f"Location: {listing.location}.")
    if listing.city:
        parts.append(f"City: {listing.city}.")
    if listing.deal_type:
        parts.append(f"Deal type: {listing.deal_type}.")
    if listing.property_type:
        parts.append(f"Property type: {listing.property_type}.")
    if listing.price is not None:
        price = f"{listing.price:,.0f}"
        currency = listing.currency or ""
        parts.append(f"Price: {price} {currency}".strip() + ".")
    if listing.bedrooms is not None:
        parts.append(f"Bedrooms: {listing.bedrooms}.")
    if listing.bathrooms is not None:
        parts.append(f"Bathrooms: {listing.bathrooms}.")
    if listing.size_value is not None:
        unit = listing.size_unit or ""
        parts.append(f"Size: {listing.size_value:g} {unit}".strip() + ".")
    if listing.furnished is not None:
        parts.append("Furnished: " + ("yes" if listing.furnished else "no") + ".")
    if listing.amenities:
        parts.append("Amenities: " + ", ".join(listing.amenities) + ".")
    if listing.reference:
        parts.append(f"Reference: {listing.reference}.")
    parts.append(
        "Price and availability are subject to confirmation by the source or Regina. "
        "Do not claim the property is still available."
    )
    return " ".join(parts)


def listing_extra(
    listing: NormalizedListing,
    *,
    dataset_id: str | None = None,
    source: str = "apify",
) -> dict[str, Any]:
    return {
        "source": source,
        "dataset_id": dataset_id,
        "city": listing.city,
        "deal_type": listing.deal_type,
        "property_type": listing.property_type,
        "price": listing.price,
        "currency": listing.currency,
        "bedrooms": listing.bedrooms,
        "bathrooms": listing.bathrooms,
        "area": listing.size_value,
        "area_unit": listing.size_unit,
        "location": listing.location,
        "reference": listing.reference,
        "furnished": listing.furnished,
        "image_urls": listing.image_urls,
        "image_url": listing.image_urls[0] if listing.image_urls else None,
        "price_period": "year" if listing.deal_type == "rent" else "total",
        "imported_at": datetime.now(UTC).isoformat(),
    }


class ApifyClient:
    def __init__(self, token: str, *, base_url: str = APIFY_API_BASE) -> None:
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx.Timeout(60, connect=10),
        )

    def close(self) -> None:
        self._client.close()

    def fetch_dataset_items(self, dataset_id: str, limit: int = 50) -> list[dict]:
        response = self._client.get(
            f"/datasets/{quote(dataset_id, safe='')}/items",
            params={"format": "json", "clean": "true", "limit": limit},
        )
        if response.status_code != 200:
            raise ApifyError("dataset_fetch_failed", status_code=response.status_code)
        try:
            data = response.json()
        except ValueError as exc:
            raise ApifyError("dataset_invalid_json") from exc
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data["items"]
        return []

    def run_actor(
        self,
        actor_id: str,
        input_data: dict | None = None,
        *,
        limit: int = 50,
        timeout_seconds: int = 600,
    ) -> list[dict]:
        return self._run(
            f"/acts/{quote(actor_id, safe='~')}/runs",
            input_data or {},
            limit=limit,
            timeout_seconds=timeout_seconds,
        )

    def run_task(
        self,
        task_id: str,
        input_data: dict | None = None,
        *,
        limit: int = 50,
        timeout_seconds: int = 600,
    ) -> list[dict]:
        return self._run(
            f"/actor-tasks/{quote(task_id, safe='~')}/runs",
            input_data or {},
            limit=limit,
            timeout_seconds=timeout_seconds,
        )

    def _run(
        self,
        path: str,
        input_data: dict,
        *,
        limit: int,
        timeout_seconds: int,
    ) -> list[dict]:
        response = self._client.post(path, json=input_data)
        if response.status_code not in (200, 201):
            raise ApifyError("run_start_failed", status_code=response.status_code)
        try:
            run = response.json().get("data") or {}
        except ValueError as exc:
            raise ApifyError("run_invalid_json") from exc
        run_id = run.get("id")
        dataset_id = run.get("defaultDatasetId")
        if not run_id:
            raise ApifyError("run_id_missing")

        deadline = time.monotonic() + timeout_seconds
        status = run.get("status")
        while status not in ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"):
            if time.monotonic() > deadline:
                raise ApifyError("run_timeout")
            time.sleep(5)
            poll = self._client.get(f"/actor-runs/{quote(run_id, safe='')}")
            if poll.status_code != 200:
                raise ApifyError("run_poll_failed", status_code=poll.status_code)
            try:
                run = poll.json().get("data") or {}
            except ValueError as exc:
                raise ApifyError("run_invalid_json") from exc
            status = run.get("status")
            dataset_id = run.get("defaultDatasetId") or dataset_id

        if status != "SUCCEEDED" or not dataset_id:
            raise ApifyError("run_not_succeeded")
        return self.fetch_dataset_items(dataset_id, limit=limit)


def default_valid_until(days: int = 7) -> datetime:
    return datetime.now(UTC) + timedelta(days=days)
