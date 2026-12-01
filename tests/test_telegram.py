from app.telegram_bot import extract_message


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
