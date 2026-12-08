from app.services.agent_search import (
    AgentPage,
    _format_page_text,
    _suggest_relaxations,
    format_agent_results,
    format_listing_caption,
)


def test_agent_results_include_source_price_and_url() -> None:
    text = format_agent_results(
        {
            "city": "dubai",
            "deal_type": "rent",
            "property_type": "apartment",
            "bedrooms": 4,
            "budget_max": 350_000,
            "currency": "AED",
        },
        [
            {
                "title": "Al Andalus Tower A",
                "source_url": "https://example.com/listing/1",
                "city": "dubai",
                "deal_type": "rent",
                "property_type": "apartment",
                "price": 300_000,
                "currency": "AED",
                "bedrooms": 4,
                "bathrooms": 5,
                "area": 2340,
                "area_unit": "sqft",
                "furnished": True,
                "location": "Al Andalus, Jumeirah Golf Estates",
                "price_period": "year",
                "source": "PropertyFinder",
            }
        ],
        "ru",
    )
    assert "Квартира в Al Andalus" in text
    assert "300 000 AED в год" in text
    assert "Открыть:" in text
    assert "5 санузлов" in text
    assert "2340 sqft" in text
    assert "с мебелью" in text
    assert "https://example.com/listing/1" in text


def test_agent_results_explain_no_matches() -> None:
    text = format_agent_results(
        {
            "city": "dubai",
            "deal_type": "buy",
            "property_type": "villa",
            "budget_max": 1_000_000,
            "currency": "AED",
        },
        [],
        "ru",
    )
    assert "Подходящих вариантов нет" in text


def test_agent_results_include_similar_list_with_links() -> None:
    text = format_agent_results(
        {
            "city": "dubai",
            "deal_type": "rent",
            "property_type": "villa",
            "budget_max": 200_000,
            "currency": "AED",
        },
        [],
        "ru",
        [
            {
                "title": "Nearby villa",
                "source_url": "https://example.com/similar/1",
                "city": "dubai",
                "deal_type": "rent",
                "property_type": "villa",
                "price": 230_000,
                "currency": "AED",
                "bedrooms": 3,
                "price_period": "year",
                "source": "PropertyFinder",
            }
        ],
    )
    assert "Подходящих вариантов нет" in text
    assert "Похожие варианты: 1" in text
    assert "https://example.com/similar/1" in text


def test_photo_caption_has_description_price_and_link() -> None:
    caption = format_listing_caption(
        {
            "title": "Exact villa",
            "source_url": "https://example.com/exact",
            "city": "dubai",
            "deal_type": "rent",
            "property_type": "villa",
            "price": 190_000,
            "currency": "AED",
            "bedrooms": 4,
            "bathrooms": 5,
            "area": 3200,
            "area_unit": "sqft",
            "furnished": True,
            "location": "Dubai Marina",
            "price_period": "year",
            "source": "PropertyFinder",
        },
        "ru",
    )
    assert "Вилла в Dubai Marina" in caption
    assert "4 спальни" in caption
    assert "190 000 AED в год" in caption
    assert "https://example.com/exact" in caption


def test_relaxation_suggestions_are_specific() -> None:
    criteria = {
        "city": "dubai",
        "deal_type": "rent",
        "property_type": "villa",
        "bedrooms": 5,
        "budget_max": 200_000,
        "currency": "AED",
        "furnished": True,
        "areas": ["Dubai Marina"],
    }
    similar = [
        {
            "title": "Nearby",
            "source_url": "https://example.com/s",
            "city": "dubai",
            "deal_type": "rent",
            "property_type": "villa",
            "price": 240_000,
            "currency": "AED",
            "bedrooms": 4,
            "furnished": False,
            "location": "Jumeirah",
            "price_period": "year",
            "source": "PropertyFinder",
        }
    ]
    suggestions = _suggest_relaxations(criteria, similar, [], similar, "ru")
    joined = " ".join(suggestions)
    assert "Поднять бюджет" in joined
    assert "Снизить спальни до 4" in joined
    assert "Расширить район" in joined


def test_suggestions_offer_other_property_type() -> None:
    criteria = {
        "city": "cape_town",
        "deal_type": "rent",
        "property_type": "villa",
        "budget_max": 100_000,
        "currency": "ZAR",
    }
    items = [
        {
            "title": "House",
            "source_url": "https://example.com/h",
            "city": "cape_town",
            "deal_type": "rent",
            "property_type": "house",
            "price": 79_000,
            "currency": "ZAR",
            "bedrooms": 4,
            "location": "Crofters Valley",
            "price_period": "month",
            "source": "Property24",
        }
    ]
    suggestions = _suggest_relaxations(criteria, items, [], [], "ru")
    assert any("Такого типа сейчас нет" in suggestion for suggestion in suggestions)


def test_page_text_shows_two_results_and_more_hint() -> None:
    items = [
        {
            "title": "House 1",
            "source_url": "https://example.com/1",
            "city": "cape_town",
            "deal_type": "rent",
            "property_type": "house",
            "price": 15_000,
            "currency": "ZAR",
            "bedrooms": 4,
            "bathrooms": 3,
            "location": "Crofters Valley",
            "price_period": "month",
            "source": "Property24",
            "_match": "exact",
            "_search_id": "abc",
        },
        {
            "title": "House 2",
            "source_url": "https://example.com/2",
            "city": "cape_town",
            "deal_type": "rent",
            "property_type": "house",
            "price": 70_000,
            "currency": "ZAR",
            "bedrooms": 4,
            "bathrooms": 3,
            "location": "San Michel",
            "price_period": "month",
            "source": "Property24",
            "_match": "exact",
            "_search_id": "abc",
        },
    ]
    text = _format_page_text(
        {"city": "cape_town", "deal_type": "rent", "property_type": "house"},
        items,
        start=0,
        end=2,
        total=5,
        exact_count=5,
        language="ru",
        has_more=True,
    )
    assert "Подходящие варианты: 1–2 из 5" in text
    assert "Есть ещё" in text
    assert text.count("Открыть:") == 2


def test_agent_page_string_is_the_message() -> None:
    page = AgentPage(text="Привет")
    assert str(page) == "Привет"
