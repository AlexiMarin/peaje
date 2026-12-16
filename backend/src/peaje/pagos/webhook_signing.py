"""Verification of pey webhooks, signed with Standard Webhooks (https://www.standardwebhooks.com/)."""

import base64
import hashlib
import hmac
import time

TOLERANCE_SECONDS = 300


def verify_standard_webhook(secret: str, headers: dict, body: bytes, now: int | None = None) -> bool:
    """Verify the webhook-signature header over the raw body, rejecting stale timestamps (replays)."""
    message_id = headers.get("webhook-id", "")
    timestamp = headers.get("webhook-timestamp", "")
    signatures = headers.get("webhook-signature", "")

    if not message_id or not timestamp.isdigit() or not signatures:
        return False

    current = int(time.time()) if now is None else now
    if abs(current - int(timestamp)) > TOLERANCE_SECONDS:
        return False

    try:
        key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
    except ValueError:
        return False

    signed_content = f"{message_id}.{timestamp}.".encode() + body
    expected = base64.b64encode(hmac.new(key, signed_content, hashlib.sha256).digest()).decode()

    for candidate in signatures.split(" "):
        version, _, signature = candidate.partition(",")
        if version == "v1" and hmac.compare_digest(signature, expected):
            return True
    return False
