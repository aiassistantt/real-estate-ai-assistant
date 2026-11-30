#!/usr/bin/env python3
"""Send a signed, fake WhatsApp webhook to the local API for testing.

This uses only test data. It never contacts Meta.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import time
import urllib.request
import uuid


def load_app_secret(env_file: str) -> str | None:
    try:
        with open(env_file, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line.startswith("WHATSAPP_APP_SECRET="):
                    value = line.split("=", 1)[1].strip().strip('"').strip("'")
                    return value or None
    except FileNotFoundError:
        return None
    return None


def build_payload(sender: str, name: str, text: str) -> dict:
    message_id = f"wamid.TEST{uuid.uuid4().hex.upper()}"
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
                                {"profile": {"name": name}, "wa_id": sender}
                            ],
                            "messages": [
                                {
                                    "from": sender,
                                    "id": message_id,
                                    "timestamp": str(int(time.time())),
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:8001/webhooks/whatsapp",
    )
    parser.add_argument(
        "--secret",
        default=None,
        help="Meta app secret; if omitted, read from --env-file",
    )
    parser.add_argument(
        "--env-file",
        default=".env",
        help="File with WHATSAPP_APP_SECRET (default: .env)",
    )
    parser.add_argument("--sender", default="15550001111")
    parser.add_argument("--name", default="Test Client")
    parser.add_argument(
        "--text", default="Hello, I am looking for an apartment in Dubai"
    )
    args = parser.parse_args()

    payload = build_payload(args.sender, args.name, args.text)
    body = json.dumps(payload).encode("utf-8")

    secret = args.secret or load_app_secret(args.env_file)
    headers = {"Content-Type": "application/json"}
    if secret:
        digest = hmac.new(
            secret.encode("utf-8"), body, hashlib.sha256
        ).hexdigest()
        headers["X-Hub-Signature-256"] = f"sha256={digest}"

    request = urllib.request.Request(
        args.url, data=body, headers=headers, method="POST"
    )

    with urllib.request.urlopen(request, timeout=10) as response:
        print("status:", response.status)
        print("body:", response.read().decode("utf-8"))
    print("wamid:", payload["entry"][0]["changes"][0]["value"]["messages"][0]["id"])


if __name__ == "__main__":
    main()
