from app.domain.listings import format_listing_matches, matches_listing

CAPE_TOWN_HOUSE = {
    "city": "cape_town",
    "deal_type": "buy",
    "property_type": "house",
    "price": 18_900_000,
    "currency": "ZAR",
    "bedrooms": 5,
    "bathrooms": 3,
}

DUBAI_APARTMENT = {
    "city": "dubai",
    "deal_type": "rent",
    "property_type": "apartment",
    "price": 300_000,
    "currency": "AED",
    "bedrooms": 4,
    "bathrooms": 5,
}


def test_cape_town_house_matches_buy_budget() -> None:
    assert matches_listing(
        CAPE_TOWN_HOUSE,
        {
            "city": "cape_town",
            "deal_type": "buy",
            "property_type": "house",
            "budget_max": 20_000_000,
            "currency": "ZAR",
        },
    )


def test_dubai_apartment_does_not_match_purchase() -> None:
    assert not matches_listing(
        DUBAI_APARTMENT,
        {"city": "dubai", "deal_type": "buy"},
    )


def test_dubai_apartment_matches_rent_budget() -> None:
    assert matches_listing(
        DUBAI_APARTMENT,
        {
            "city": "dubai",
            "deal_type": "rent",
            "property_type": "apartment",
            "budget_max": 350_000,
            "currency": "AED",
        },
    )


def test_currency_mismatch_is_rejected() -> None:
    assert not matches_listing(
        CAPE_TOWN_HOUSE,
        {
            "city": "cape_town",
            "deal_type": "buy",
            "budget_max": 20_000_000,
            "currency": "RUB",
        },
    )


def test_format_listing_matches_contains_source_url() -> None:
    text = format_listing_matches(
        [
            {
                "title": "Crofters Valley house",
                "source_url": "https://example.com/listing/1",
                "city": "cape_town",
                "deal_type": "buy",
                "property_type": "house",
                "price": 18_900_000,
                "currency": "ZAR",
                "bedrooms": 5,
            }
        ],
        "en",
    )
    assert text is not None
    assert "Crofters Valley house" in text
    assert "18 900 000 ZAR" in text
    assert "https://example.com/listing/1" in text


def test_furnished_filter_rejects_unknown_and_unfurnished() -> None:
    assert not matches_listing(
        {**DUBAI_APARTMENT, "furnished": None},
        {"city": "dubai", "deal_type": "rent", "furnished": True},
    )
    assert not matches_listing(
        {**DUBAI_APARTMENT, "furnished": False},
        {"city": "dubai", "deal_type": "rent", "furnished": True},
    )
    assert matches_listing(
        {**DUBAI_APARTMENT, "furnished": True},
        {"city": "dubai", "deal_type": "rent", "furnished": True},
    )


def test_bedrooms_filter_accepts_more_bedrooms() -> None:
    assert matches_listing(
        CAPE_TOWN_HOUSE,
        {"city": "cape_town", "deal_type": "buy", "bedrooms": 4},
    )
    assert not matches_listing(
        CAPE_TOWN_HOUSE,
        {"city": "cape_town", "deal_type": "buy", "bedrooms": 6},
    )
