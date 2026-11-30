#!/usr/bin/env python3
"""Configure Green-API webhooks and show instance state safely.

Run inside the greenapi-bridge container:

    docker compose run --rm --no-deps --entrypoint python greenapi-bridge \
        scripts/greenapi_setup.py

Secrets are never printed.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx
from dotenv import dotenv_values

PROJECT_ENV = Path("/app/.env")


def _value(name: str) -> str:
    if os.environ.get(name):
        return os.environ[name]
    if PROJECT_ENV.exists():
        return (dotenv_values(PROJECT_ENV).get(name) or "").strip()
    return ""


def main() -> int:
    api_url = _value("GREENAPI_API_URL").rstrip("/") or "https://api.green-api.com"
    instance_id = _value("GREENAPI_ID_INSTANCE")
    token = _value("GREENAPI_API_TOKEN")
    secret = _value("GREENAPI_WEBHOOK_SECRET")

    missing = [
        name
        for name, value in (
            ("GREENAPI_ID_INSTANCE", instance_id),
            ("GREENAPI_API_TOKEN", token),
            ("GREENAPI_WEBHOOK_SECRET", secret),
        )
        if not value
    ]
    if missing:
        print("Missing:", ", ".join(missing))
        return 1

    base = f"{api_url}/waInstance{instance_id}"
    timeout = httpx.Timeout(30)

    try:
        state_response = httpx.get(
            f"{base}/getStateInstance/{token}", timeout=timeout
        )
    except httpx.HTTPError as exc:
        print("Green-API state: NETWORK ERROR", type(exc).__name__)
        return 2

    if state_response.status_code != 200:
        print("Green-API state: HTTP", state_response.status_code)
        try:
            data = state_response.json()
            print("  code:", data.get("code"), "message:", str(data.get("message"))[:120])
        except ValueError:
            pass
        return 2

    state = (state_response.json() or {}).get("stateInstance")
    print("Green-API state:", state)

    webhook_url = f"https://hansslanda.ru/greenapi/webhook/{secret}"
    settings_payload = {
        "webhookUrl": webhook_url,
        "webhookUrlToken": "",
        "incomingWebhook": "yes",
        "outgoingWebhook": "no",
        "outgoingMessageWebhook": "no",
        "outgoingAPIMessageWebhook": "no",
        "stateWebhook": "yes",
        "deviceWebhook": "no",
        "markIncomingMessagesReaded": "no",
        "delaySendMessagesMilliseconds": 500,
    }

    try:
        settings_response = httpx.post(
            f"{base}/setSettings/{token}",
            json=settings_payload,
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        print("Green-API settings: NETWORK ERROR", type(exc).__name__)
        return 2

    if settings_response.status_code != 200:
        print("Green-API settings: HTTP", settings_response.status_code)
        try:
            data = settings_response.json()
            print("  code:", data.get("code"), "message:", str(data.get("message"))[:120])
        except ValueError:
            pass
        return 2

    print("Green-API settings: webhook set")

    if state != "authorized":
        print(
            "Instance is not authorized yet. Open the Green-API console, "
            "scan the QR with a spare WhatsApp number, then run this script again."
        )
        return 3

    print("Instance is authorized. Send a WhatsApp message to the connected number.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
