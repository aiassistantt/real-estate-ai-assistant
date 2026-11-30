import hashlib
import hmac

from fastapi.testclient import TestClient

from app.integrations.whatsapp.parser import build_events, extract_text
from app.integrations.whatsapp.signature import verify_signature
from app.main import app

client = TestClient(app)


def _payload() -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-test",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550000000",
                                "phone_number_id": "test-phone-id",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "Test Client"},
                                    "wa_id": "15550001111",
                                }
                            ],
                            "messages": [
                                {
                                    "from": "15550001111",
                                    "id": "wamid.TEST0001",
                                    "timestamp": "1700000000",
                                    "type": "text",
                                    "text": {"body": "Hello, Dubai apartment"},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def test_webhook_verification_success() -> None:
    response = client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "test-verify-token",
            "hub.challenge": "challenge-123",
        },
    )

    assert response.status_code == 200
    assert response.text == "challenge-123"


def test_webhook_verification_rejects_wrong_token() -> None:
    response = client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong",
            "hub.challenge": "challenge-123",
        },
    )

    assert response.status_code == 403


def test_webhook_rejects_invalid_signature() -> None:
    response = client.post(
        "/webhooks/whatsapp",
        content=b'{"object":"whatsapp_business_account"}',
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": "sha256=deadbeef",
        },
    )

    assert response.status_code == 401


def test_signature_round_trip() -> None:
    body = b'{"hello":"world"}'
    digest = hmac.new(b"test-app-secret", body, hashlib.sha256).hexdigest()

    assert verify_signature(body, f"sha256={digest}", "test-app-secret")
    assert not verify_signature(body, f"sha256={digest}", "other-secret")
    assert not verify_signature(body, None, "test-app-secret")


def test_build_events_deduplicates_by_wamid() -> None:
    events = build_events(_payload())

    assert len(events) == 1
    assert events[0].event_type == "inbound_message"
    assert events[0].dedupe_key == "wa_msg:wamid.TEST0001"
    assert events[0].payload["contact_name"] == "Test Client"
    assert events[0].payload["message"]["text"]["body"] == "Hello, Dubai apartment"


def test_extract_text_supports_reply_buttons() -> None:
    message = {
        "type": "interactive",
        "interactive": {"button_reply": {"title": "Rent"}},
    }

    assert extract_text(message) == "Rent"
