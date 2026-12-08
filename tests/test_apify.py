from app.integrations.apify import listing_content, listing_extra, normalize_item


def _item():
    return {
        "title": "Golf View | Penthouse | View Today",
        "url": (
            "https://www.propertyfinder.ae/en/plp/rent/"
            "apartment-for-rent-dubai-jumeirah-golf-estates-"
            "al-andalus-al-andalus-tower-a-156002575.html"
        ),
        "price": {"value": 300000, "currency": "AED", "period": "yearly"},
        "bedrooms": 4,
        "bathrooms": 5,
        "size": {"value": 2340, "unit": "sqft"},
        "location": {
            "full_name": (
                "Al Andalus Tower A, Al Andalus, Jumeirah Golf Estates, Dubai"
            )
        },
        "propertyType": "Apartment",
        "amenities": [{"name": "Balcony"}, {"name": "Shared Pool"}],
        "reference": "MRP-R-1418",
        "broker": {
            "name": "Broker Name",
            "phone": "+971500000000",
            "email": "broker@example.com",
        },
        "description": "A very long copyrighted listing description.",
        "images": {
            "property": [
                {
                    "small": "https://images.example.com/small.jpg",
                    "full": "https://images.example.com/full.jpg",
                }
            ]
        },
    }


def test_normalize_apify_item() -> None:
    listing = normalize_item(_item())
    assert listing is not None
    assert listing.price == 300000
    assert listing.currency == "AED"
    assert listing.city == "dubai"
    assert listing.deal_type == "rent"
    assert listing.property_type == "apartment"
    assert listing.bedrooms == 4
    assert listing.bathrooms == 5
    assert listing.size_value == 2340
    assert listing.size_unit == "sqft"
    assert listing.reference == "MRP-R-1418"
    assert "Balcony" in listing.amenities
    assert listing.image_urls[0] == "https://images.example.com/full.jpg"


def test_content_excludes_broker_contacts_and_description() -> None:
    listing = normalize_item(_item())
    assert listing is not None
    content = listing_content(listing)
    assert "300,000" in content
    assert "AED" in content
    assert "Al Andalus" in content
    assert "Broker Name" not in content
    assert "+971500000000" not in content
    assert "broker@example.com" not in content
    assert "copyrighted listing description" not in content


def test_skip_item_without_url() -> None:
    item = _item()
    item.pop("url")
    assert normalize_item(item) is None


def test_cape_town_listing_detection() -> None:
    item = {
        "title": "5 Bedroom House for sale in Crofters Valley",
        "url": "https://www.property24.com/for-sale/crofters-valley/noordhoek/western-cape/9083/117780545",
        "price": "R 18 900 000",
        "bedrooms": 5,
        "bathrooms": 3,
        "location": "Crofters Valley, Noordhoek",
    }
    listing = normalize_item(item)
    assert listing is not None
    assert listing.city == "cape_town"
    assert listing.deal_type == "buy"
    assert listing.currency == "ZAR"
    assert listing.price == 18_900_000


def test_furnished_normalization() -> None:
    item = _item()
    item["furnished"] = "NO"
    listing = normalize_item(item)
    assert listing is not None
    assert listing.furnished is False
    extra = listing_extra(listing)
    assert extra["furnished"] is False
    assert extra["bedrooms"] == 4
    assert extra["location"].startswith("Al Andalus Tower A")
    assert extra["price_period"] == "year"
