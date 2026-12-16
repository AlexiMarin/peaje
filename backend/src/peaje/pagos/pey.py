"""Client for the pey API (https://docs.pey.mx). Same approach as cobro-ya: stdlib only, retries on 429/5xx GETs."""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

from peaje.common import config, log

TIMEOUT_SECONDS = 8
RETRY_DELAYS = (0.3, 0.9)
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}

Sender = Callable[[str, str, dict, bytes | None, float], tuple[int, bytes]]


class PeyError(Exception):
    """An error answered by pey, or a failure to reach it (status 0)."""

    def __init__(self, status: int, code: str, message: str):
        """Create an error with the HTTP status, pey error type and message."""
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def send_http(method: str, url: str, headers: dict, body: bytes | None, timeout: float) -> tuple[int, bytes]:
    """Send an HTTP request and return the status and body, also for 4xx and 5xx answers."""
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return answer.status, answer.read()
    except urllib.error.HTTPError as answer:
        return answer.code, answer.read()


sender: Sender = send_http


def create_payment_link(amount_cents: int, success_url: str, back_url: str, client_reference_id: str,
                        metadata: dict) -> dict:
    """Create a pey payment page (CoDi and cards) for a fixed amount. Returns id and url."""
    body = {
        "amount": round(amount_cents / 100, 2),
        "successUrl": success_url,
        "backUrl": back_url,
        "clientReferenceId": client_reference_id,
        "metadata": metadata,
        "hasTip": False,
        "isMultiplePayments": False,
    }
    return _request("POST", "/payment-link/create", body)


def get_payment_link(payment_link_id: str) -> dict:
    """Return a payment link with its status and settled transactions."""
    return _request("GET", "/payment-link/" + urllib.parse.quote(payment_link_id, safe=""))


def _request(method: str, path: str, body: dict | None = None) -> dict:
    url = os.environ.get("PEY_API_URL", "https://api.pey.mx").rstrip("/") + path
    headers = {
        "Authorization": f"Bearer {config.secret('PEY_API_KEY')}",
        "Accept": "application/json",
    }
    payload = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        payload = json.dumps(body).encode("utf-8")

    attempts = len(RETRY_DELAYS) + 1
    for attempt in range(attempts):
        try:
            status, data = sender(method, url, headers, payload, TIMEOUT_SECONDS)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if method == "GET" and attempt < attempts - 1:
                time.sleep(RETRY_DELAYS[attempt])
                continue
            raise PeyError(0, "UNREACHABLE", "Could not reach pey.") from exc

        if 200 <= status < 300:
            return json.loads(data) if data else {}

        retry = status == 429 or (method == "GET" and status in RETRYABLE_STATUSES)
        if retry and attempt < attempts - 1:
            log.warning("pey retry", path=path, status=status, attempt=attempt + 1)
            time.sleep(RETRY_DELAYS[attempt])
            continue

        raise _error(status, data)

    raise PeyError(0, "UNREACHABLE", "Could not reach pey.")


def _error(status: int, data: bytes) -> PeyError:
    try:
        error = (json.loads(data) or {}).get("error") or {}
    except (ValueError, AttributeError):
        error = {}
    code = str(error.get("type") or error.get("code") or f"HTTP_{status}")
    message = str(error.get("message") or f"pey answered with HTTP {status}.")
    return PeyError(status, code, message)
