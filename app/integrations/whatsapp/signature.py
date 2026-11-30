"""Webhook signature and verification-token checks."""

import hashlib
import hmac


def verify_signature(
    raw_body: bytes,
    signature_header: str | None,
    app_secret: str,
) -> bool:
    """Validate Meta's ``X-Hub-Signature-256`` header in constant time."""
    if not signature_header or not signature_header.startswith("sha256="):
        return False

    received = signature_header.removeprefix("sha256=").strip()
    expected = hmac.new(
        app_secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(received, expected)


def verify_webhook_token(received: str | None, expected: str | None) -> bool:
    if not received or not expected:
        return False
    return hmac.compare_digest(received, expected)
