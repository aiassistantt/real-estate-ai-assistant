from app.integrations.property24 import build_search_url, parse_cards


def test_crofters_area_builds_specific_url() -> None:
    url = build_search_url(
        {"city": "cape_town", "deal_type": "buy", "areas": ["Crofters Valley"]}
    )
    assert url == (
        "https://www.property24.com/for-sale/crofters-valley/"
        "noordhoek/western-cape/9083"
    )


def test_dubai_is_not_a_property24_search() -> None:
    assert build_search_url({"city": "dubai", "deal_type": "buy"}) is None


def test_parse_property24_card() -> None:
    html = """
    <div class="p24_regularTile">
      <a href="/for-sale/crofters-valley/noordhoek/western-cape/9083/117780545">
        <img src="https://images.prop24.com/387545977/Crop600x400" />
        <span class="p24_title">5 Bedroom House for sale in Crofters Valley</span>
        <span class="p24_price">R 18 900 000</span>
        <span class="p24_location">Crofters Valley, Noordhoek</span>
        <span class="p24_icons">
          <span class="p24_featureDetails">5</span>
          <span class="p24_featureDetails">3</span>
          <span class="p24_featureDetails p24_size">4 620 m²</span>
        </span>
      </a>
    </div>
    """
    cards = parse_cards(html, deal_type="buy")
    assert len(cards) == 1
    card = cards[0]
    assert card["source"] == "Property24"
    assert card["city"] == "cape_town"
    assert card["deal_type"] == "buy"
    assert card["property_type"] == "house"
    assert card["bedrooms"] == 5
    assert card["price"] == 18_900_000
    assert card["bathrooms"] == 3
    assert card["area"] == 4620
    assert card["area_unit"] == "m²"
    assert card["currency"] == "ZAR"
    assert card["location"] == "Crofters Valley, Noordhoek"
    assert card["image_url"] == "https://images.prop24.com/387545977/Crop600x400"
    assert card["price_period"] == "total"
    assert card["source_url"].endswith("/117780545")


def test_parse_lazy_property24_image() -> None:
    html = """
    <div class="p24_regularTile">
      <a href="/to-rent/noordhoek/western-cape/479/123456">
        <img class="js_P24_listingImage" src="/blank.gif"
             lazy-src="https://images.prop24.com/367630430/Crop600x400" />
        <span class="p24_title">3 Bedroom House to rent in Noordhoek</span>
        <span class="p24_price">R 79 000</span>
        <span class="p24_location">Noordhoek</span>
      </a>
    </div>
    """
    cards = parse_cards(html, deal_type="rent")
    assert cards[0]["image_url"] == (
        "https://images.prop24.com/367630430/Crop600x400"
    )


def test_rent_crofters_area_builds_specific_url() -> None:
    url = build_search_url(
        {"city": "cape_town", "deal_type": "rent", "areas": ["Crofters Valley"]}
    )
    assert url == (
        "https://www.property24.com/to-rent/crofters-valley/"
        "noordhoek/western-cape/9083"
    )
