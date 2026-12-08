from app.telegram_bot import (
    _photo_keyboard,
    _photo_urls,
    _results_keyboard,
    extract_callback,
    extract_message,
)


def _update(**overrides):
    update = {
        "update_id": 1,
        "message": {
            "message_id": 10,
            "from": {
                "id": 123,
                "is_bot": False,
                "first_name": "Test",
                "last_name": "Client",
                "language_code": "ru",
            },
            "chat": {"id": 123, "type": "private"},
            "text": "Ищу квартиру в Дубае",
        },
    }
    update["message"].update(overrides)
    return update


def test_extract_private_text_message() -> None:
    message = extract_message(_update())
    assert message is not None
    assert message.chat_id == 123
    assert message.message_id == 10
    assert message.text == "Ищу квартиру в Дубае"
    assert message.profile_name == "Test Client"
    assert message.language_code == "ru"


def test_ignore_group_chat() -> None:
    update = _update(chat={"id": -100, "type": "supergroup"})
    assert extract_message(update) is None


def test_ignore_bot_message() -> None:
    update = _update(
        **{
            "from": {
                "id": 1,
                "is_bot": True,
                "first_name": "Bot",
            }
        }
    )
    assert extract_message(update) is None


def test_ignore_non_text() -> None:
    update = _update(text=None)
    assert extract_message(update) is None


def test_ignore_missing_ids() -> None:
    update = _update(message_id=None)
    assert extract_message(update) is None


def test_agent_help_uses_agent_text(monkeypatch) -> None:
    import app.telegram_bot as telegram_bot

    sent: list[tuple[int, str]] = []
    monkeypatch.setattr(telegram_bot, "AGENT_IDS", {123})
    monkeypatch.setattr(
        telegram_bot,
        "_send",
        lambda client, chat_id, text: sent.append((chat_id, text)) or 1,
    )
    telegram_bot._handle_update(None, _update(text="/help"))
    assert sent
    assert "помогу подобрать" in sent[0][1]


def test_extract_photo_callback() -> None:
    callback = extract_callback(
        {
            "callback_query": {
                "id": "cb-1",
                "from": {"id": 123, "language_code": "ru"},
                "data": "photo:2",
                "message": {"chat": {"id": 123, "type": "private"}},
            }
        }
    )
    assert callback is not None
    assert callback.callback_id == "cb-1"
    assert callback.chat_id == 123
    assert callback.data == "photo:2"


def test_photo_keyboard_buttons() -> None:
    markup = _photo_keyboard(4)
    assert markup is not None
    assert markup["inline_keyboard"][0][0]["callback_data"] == "photo:1"
    assert markup["inline_keyboard"][1][0]["callback_data"] == "photo:4"


def test_photo_keyboard_is_localized() -> None:
    markup = _photo_keyboard(1, "abc", "en")
    assert markup is not None
    assert markup["inline_keyboard"][0][0]["text"] == "Photo 1"


def test_photo_urls_ignore_blank_placeholders() -> None:
    assert _photo_urls(
        {
            "image_url": "https://www.property24.com/blank.gif",
            "image_urls": ["https://images.prop24.com/1/Crop600x400"],
        }
    ) == ["https://images.prop24.com/1/Crop600x400"]


def test_agent_search_is_available_to_any_private_chat(monkeypatch) -> None:
    import app.telegram_bot as telegram_bot

    sent: list[tuple[int, str]] = []
    monkeypatch.setattr(telegram_bot, "AGENT_FOR_ALL", True)
    monkeypatch.setattr(telegram_bot, "AGENT_IDS", set())
    monkeypatch.setattr(
        telegram_bot,
        "_send",
        lambda client, chat_id, text, reply_markup=None: sent.append(
            (chat_id, text)
        )
        or 1,
    )
    telegram_bot._handle_update(
        None, _update(chat={"id": 999, "type": "private"}, text="/help")
    )
    assert sent
    assert sent[0][0] == 999
    assert "помогу подобрать" in sent[0][1]


def test_results_keyboard_has_page_photos_and_more() -> None:
    class Page:
        items = [{"title": "A"}, {"title": "B"}]
        start = 2
        has_more = True
        search_id = "abc"

    markup = _results_keyboard(Page(), "ru")
    assert markup is not None
    rows = markup["inline_keyboard"]
    assert rows[0][0]["callback_data"] == "photo:abc:3"
    assert rows[0][1]["callback_data"] == "photo:abc:4"
    assert rows[-1][0]["callback_data"] == "more:abc"
