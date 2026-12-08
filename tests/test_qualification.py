from app.domain.knowledge import chunk_text
from app.domain.qualification import (
    detect_language,
    evaluate,
    is_question,
    merge_extracted,
    next_slot,
    question_for,
)
from app.integrations.ai.extraction import _regex_extract


def _slots(**values):
    return {
        key: {"value": value, "status": "answered", "asked_count": 0}
        for key, value in values.items()
    }


def test_merge_does_not_erase_known_values() -> None:
    slots = _slots(city="dubai")
    slots, changed = merge_extracted(slots, {"city": "unknown", "deal_type": "rent"})
    assert slots["city"]["value"] == "dubai"
    assert slots["deal_type"]["value"] == "rent"
    assert changed == ["deal_type"]


def test_next_slot_reasks_unanswered_mandatory_city() -> None:
    slots = {
        "city": {"value": None, "status": "asked", "asked_count": 1},
    }
    assert next_slot(slots) == "city"


def test_next_slot_skips_asked_mandatory_after_two_attempts() -> None:
    slots = {
        "city": {"value": None, "status": "asked", "asked_count": 2},
    }
    assert next_slot(slots) == "deal_type"


def test_next_slot_asks_currency_after_budget() -> None:
    slots = _slots(
        city="dubai",
        deal_type="buy",
        property_type="apartment",
        budget={"min": 1_000_000, "max": 1_000_000},
    )
    assert next_slot(slots) == "currency"


def test_next_slot_none_when_all_mandatory_answered() -> None:
    slots = _slots(
        city="dubai",
        deal_type="buy",
        property_type="apartment",
        budget={"min": 1_000_000, "max": 1_000_000},
        currency="AED",
        timeline="30_days",
        purpose="living",
    )
    assert next_slot(slots) is None


def test_scoring_hot_for_preapproved_budget() -> None:
    slots = _slots(
        city="dubai",
        deal_type="buy",
        property_type="apartment",
        budget={"min": 2_500_000, "max": 2_500_000},
        currency="AED",
        timeline="30_days",
        purpose="living",
        financing="preapproved",
    )
    result = evaluate(slots, {"has_contact": True})
    assert result.temperature == "hot"
    assert result.hard_trigger is True
    assert result.score >= 70


def test_scoring_warm_and_cold() -> None:
    warm_slots = _slots(
        city="cape_town",
        deal_type="rent",
        property_type="apartment",
        budget={"min": 30_000, "max": 30_000},
        currency="ZAR",
        timeline="3_6_months",
    )
    assert evaluate(warm_slots).temperature in ("warm", "hot")

    cold_slots = _slots(city="dubai")
    assert evaluate(cold_slots).temperature == "cold"


def test_explicit_human_is_hard_trigger() -> None:
    result = evaluate(_slots(city="dubai"), {"explicit_human_request": True})
    assert result.hard_trigger is True
    assert result.temperature == "hot"


def test_language_and_question_detection() -> None:
    assert detect_language("Ищу квартиру") == "ru"
    assert detect_language("Looking for an apartment") == "en"
    assert is_question("Сколько стоит квартира?")
    assert not is_question("Ищу квартиру в Дубае")


def test_regex_extraction_ru() -> None:
    data = _regex_extract(
        "Ищу 2-комнатную квартиру в Дубае, бюджет 1.2 млн AED, "
        "готов купить в течение месяца"
    )
    assert data["city"] == "dubai"
    assert data["deal_type"] == "buy"
    assert data["property_type"] == "apartment"
    assert data["currency"] == "AED"
    assert data["budget_min"] == 1_200_000
    assert data["timeline"] == "30_days"


def test_regex_extraction_en_viewing() -> None:
    data = _regex_extract(
        "I want to rent a villa in Cape Town for 50,000 ZAR, viewing this week"
    )
    assert data["city"] == "cape_town"
    assert data["deal_type"] == "rent"
    assert data["property_type"] == "villa"
    assert data["currency"] == "ZAR"
    assert data["budget_min"] == 50_000
    assert data["viewing_within_7_days"] is True


def test_chunking_and_questions() -> None:
    chunks = chunk_text("First paragraph.\n\nSecond paragraph.\n\nThird paragraph.")
    assert chunks
    assert question_for("city", "ru")
    assert question_for("city", "en")


def test_regex_extraction_house() -> None:
    data = _regex_extract("Ищу дом в Кейптауне, бюджет 19 млн ZAR, покупка")
    assert data["city"] == "cape_town"
    assert data["deal_type"] == "buy"
    assert data["property_type"] == "house"
    assert data["currency"] == "ZAR"
    assert data["budget_min"] == 19_000_000


def test_regex_timeline_six_plus() -> None:
    data = _regex_extract("готов через 6+ месяцев")
    assert data["timeline"] == "6_plus"


def test_regex_timeline_three_to_six() -> None:
    data = _regex_extract("решу в течение 3-6 месяцев")
    assert data["timeline"] == "3_6_months"


def test_merge_accepts_canonical_six_plus() -> None:
    slots, changed = merge_extracted({}, {"timeline": "6_plus"})
    assert slots["timeline"]["value"] == "6_plus"
    assert "timeline" in changed
