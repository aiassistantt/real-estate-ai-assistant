from app.domain.search_criteria import (
    criteria_summary,
    fallback_search_criteria,
    merge_criteria,
    missing_fields,
    question_for_missing,
)


def test_cape_town_house_criteria() -> None:
    result = fallback_search_criteria(
        "Кейптаун, покупка, дом, 5 спален, до 19 млн ZAR"
    )
    assert result["city"] == "cape_town"
    assert result["deal_type"] == "buy"
    assert result["property_type"] == "house"
    assert result["bedrooms"] == 5
    assert result["budget_max"] == 19_000_000
    assert result["currency"] == "ZAR"


def test_dubai_furnished_rent_criteria() -> None:
    result = fallback_search_criteria(
        "Дубай, аренда, квартира, 3 спальни, до 100k AED с мебелью"
    )
    assert result["city"] == "dubai"
    assert result["deal_type"] == "rent"
    assert result["property_type"] == "apartment"
    assert result["bedrooms"] == 3
    assert result["budget_max"] == 100_000
    assert result["furnished"] is True


def test_merge_keeps_previous_when_followup_only_changes_budget() -> None:
    previous = {
        "city": "dubai",
        "deal_type": "rent",
        "property_type": "apartment",
        "bedrooms": 3,
        "currency": "AED",
    }
    new = fallback_search_criteria("а теперь до 600к", previous)
    merged = merge_criteria(previous, new)
    assert merged["city"] == "dubai"
    assert merged["property_type"] == "apartment"
    assert merged["bedrooms"] == 3
    assert merged["budget_max"] == 600_000


def test_millions_word_is_scaled() -> None:
    result = fallback_search_criteria(
        "Дубай, покупка, вилла, до 2 миллионов AED"
    )
    assert result["budget_max"] == 2_000_000


def test_missing_currency_is_asked() -> None:
    missing = missing_fields(
        {"city": "cape_town", "deal_type": "buy", "budget_max": 19_000_000}
    )
    assert missing == ["currency"]


def test_missing_fields_asks_city_first() -> None:
    missing = missing_fields({"deal_type": "buy"})
    assert missing == ["city", "budget"]
    assert "Дубай" in question_for_missing("city", "ru")


def test_criteria_summary_shows_rent_period() -> None:
    text = criteria_summary(
        {
            "city": "dubai",
            "deal_type": "rent",
            "property_type": "villa",
            "budget_max": 200_000,
            "currency": "AED",
        },
        "ru",
    )
    assert "в год" in text


def test_criteria_summary_contains_budget_and_currency() -> None:
    text = criteria_summary(
        {
            "city": "cape_town",
            "deal_type": "buy",
            "property_type": "house",
            "bedrooms": 5,
            "budget_max": 19_000_000,
            "currency": "ZAR",
        },
        "ru",
    )
    assert "Кейптаун" in text
    assert "дом" in text
    assert "5 спален" in text
    assert "19 000 000 ZAR" in text
