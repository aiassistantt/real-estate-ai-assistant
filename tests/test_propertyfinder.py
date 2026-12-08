import pytest

from app.integrations.propertyfinder import (
    PropertyFinderError,
    _raise_for_actor_error,
    build_search_url,
)


def test_dubai_villa_purchase_uses_villa_category() -> None:
    url = build_search_url(
        {"city": "dubai", "deal_type": "buy", "property_type": "villa"}
    )
    assert url == (
        "https://www.propertyfinder.ae/en/search?c=1&l=1&t=2"
    )


def test_dubai_apartment_rent_uses_apartment_category() -> None:
    url = build_search_url(
        {"city": "dubai", "deal_type": "rent", "property_type": "apartment"}
    )
    assert url == (
        "https://www.propertyfinder.ae/en/search?c=2&l=1&t=1"
    )


def test_cape_town_is_not_a_propertyfinder_search() -> None:
    assert build_search_url({"city": "cape_town", "deal_type": "buy"}) is None


def test_dubai_villa_rent_uses_rent_and_villa_params() -> None:
    url = build_search_url(
        {"city": "dubai", "deal_type": "rent", "property_type": "villa"}
    )
    assert url == "https://www.propertyfinder.ae/en/search?c=2&l=1&t=2"


def test_dubai_apartment_buy_uses_buy_and_apartment_params() -> None:
    url = build_search_url(
        {"city": "dubai", "deal_type": "buy", "property_type": "apartment"}
    )
    assert url == "https://www.propertyfinder.ae/en/search?c=1&l=1&t=1"


def test_actor_rate_limit_is_not_reported_as_no_matches() -> None:
    with pytest.raises(PropertyFinderError) as exc:
        _raise_for_actor_error(
            [{"message": "Daily rate limit reached (5 runs per calendar day)."}]
        )
    assert exc.value.code == "rate_limit"
