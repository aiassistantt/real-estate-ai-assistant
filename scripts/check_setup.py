#!/usr/bin/env python3
"""Safe setup diagnostics for the WhatsApp + AI integration.

Never prints secret values. Run inside the api container:

    docker compose run --rm --no-deps --entrypoint python api \
        scripts/check_setup.py --online
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import Settings  # noqa: E402

SECRET_KEYS = (
    "OPENROUTER_API_KEY",
    "WHATSAPP_ACCESS_TOKEN",
    "WHATSAPP_APP_SECRET",
    "WHATSAPP_VERIFY_TOKEN",
)
DISPLAY_KEYS = (
    "APP_ENV",
    "AI_PROVIDER",
    "OPENROUTER_MODEL",
    "WHATSAPP_PROVIDER",
    "WHATSAPP_VERIFY_SIGNATURE",
    "WHATSAPP_PHONE_NUMBER_ID",
    *SECRET_KEYS,
)


def _values() -> dict[str, str | None]:
    values: dict[str, str | None] = {}
    env_path = Path(".env")
    if env_path.exists():
        values.update(
            {k: v for k, v in dotenv_values(env_path).items() if v is not None}
        )
    for key in DISPLAY_KEYS:
        if os.environ.get(key) is not None:
            values[key] = os.environ[key]
    return values


def _present(value: str | None) -> str:
    return "set" if value else "MISSING"


def _print_basic(values: dict[str, str | None]) -> None:
    for key in (
        "APP_ENV",
        "AI_PROVIDER",
        "OPENROUTER_MODEL",
        "WHATSAPP_PROVIDER",
        "WHATSAPP_VERIFY_SIGNATURE",
    ):
        print(f"{key}: {values.get(key, '(default)')}")

    for key in SECRET_KEYS:
        print(f"{key}: {_present(values.get(key))}")

    phone_id = values.get("WHATSAPP_PHONE_NUMBER_ID")
    print(f"WHATSAPP_PHONE_NUMBER_ID: {_present(phone_id)}")


def _load_settings() -> Settings | None:
    try:
        settings = Settings()
        print("config: OK")
        return settings
    except Exception as exc:  # pydantic ValidationError and friends
        print("config: INVALID")
        errors = getattr(exc, "errors", None)
        if callable(errors):
            for error in errors():
                location = ".".join(str(part) for part in error["loc"])
                print(f"  - {location}: {error['msg']}")
        else:
            print(f"  - {type(exc).__name__}: {exc}")
        return None


def _check_openrouter(settings: Settings) -> bool:
    if settings.ai_provider != "openrouter":
        print("OpenRouter: skipped (AI_PROVIDER is not openrouter)")
        return True

    import httpx

    key = settings.openrouter_key
    if not key:
        print("OpenRouter: MISSING KEY")
        return False

    url = settings.openrouter_base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": settings.openrouter_model,
        "max_tokens": 8,
        "messages": [{"role": "user", "content": "Reply with OK"}],
    }
    try:
        response = httpx.post(
            url,
            headers={"Authorization": f"Bearer {key}"},
            json=payload,
            timeout=30,
        )
    except httpx.HTTPError as exc:
        print(f"OpenRouter: NETWORK ERROR ({type(exc).__name__})")
        return False

    if response.status_code != 200:
        print(f"OpenRouter: HTTP {response.status_code}")
        try:
            error = response.json().get("error") or {}
            print(f"  code: {error.get('code')} type: {error.get('type')}")
        except ValueError:
            pass
        return False

    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        print("OpenRouter: 200 but unexpected response shape")
        return False

    preview = (content or "").strip().replace("\n", " ")[:40]
    print(f"OpenRouter: 200 OK, model={settings.openrouter_model}, reply={preview!r}")
    return True


def _check_meta(settings: Settings) -> bool:
    if settings.whatsapp_provider != "cloud":
        print("Meta: skipped (WHATSAPP_PROVIDER is not cloud)")
        return True

    import httpx

    token = settings.whatsapp_token
    phone_id = settings.whatsapp_phone_number_id
    if not token or not phone_id:
        print("Meta: MISSING TOKEN OR PHONE_NUMBER_ID")
        return False

    url = (
        f"https://graph.facebook.com/{settings.whatsapp_api_version}/{phone_id}"
    )
    try:
        response = httpx.get(
            url,
            params={
                "fields": "display_phone_number,verified_name,quality_rating"
            },
            headers={"Authorization": f"Bearer {token}"},
            timeout=20,
        )
    except httpx.HTTPError as exc:
        print(f"Meta: NETWORK ERROR ({type(exc).__name__})")
        return False

    if response.status_code != 200:
        print(f"Meta: HTTP {response.status_code}")
        try:
            error = response.json().get("error") or {}
            print(f"  code: {error.get('code')} type: {error.get('type')}")
        except ValueError:
            pass
        return False

    try:
        data = response.json()
    except ValueError:
        print("Meta: 200 but non-JSON response")
        return False

    print(
        "Meta: 200 OK, "
        f"number={data.get('display_phone_number')}, "
        f"name={data.get('verified_name')}, "
        f"quality={data.get('quality_rating')}"
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--online",
        action="store_true",
        help="Also call OpenRouter and Meta Graph API",
    )
    args = parser.parse_args()

    values = _values()
    print("=== Real Estate AI Assistant: setup check ===")
    _print_basic(values)

    settings = _load_settings()
    if settings is None:
        return 1

    if args.online:
        print("--- online checks ---")
        ok_openrouter = _check_openrouter(settings)
        ok_meta = _check_meta(settings)
        return 0 if ok_openrouter and ok_meta else 2

    return 0


if __name__ == "__main__":
    sys.exit(main())
