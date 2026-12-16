"""Asks the pagos service whether a ticket is paid. The only call from the local network to the internet."""

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from peaje.common import config

TIMEOUT_SECONDS = 5


class PagosUnavailable(Exception):
    """The pagos service could not be reached or answered an error."""


def _url() -> str:
    url = os.environ.get("PAGOS_INTERNAL_URL") or os.environ.get("PAGOS_PUBLIC_URL", "")
    return url.rstrip("/")


def send_http(url: str, headers: dict) -> tuple[int, bytes]:
    """GET a URL and return status and body."""
    request = urllib.request.Request(url, headers=headers)  # noqa: S310 (URL comes from configuration)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as answer:  # noqa: S310
            return answer.status, answer.read()
    except urllib.error.HTTPError as answer:
        return answer.code, answer.read()


sender = send_http


def payment_status(ticket_id: str) -> dict:
    """Return ``{"status": "paid"|"pending"|"none", "paidAt": int|None}``."""
    url = f"{_url()}/internal/tickets/{urllib.parse.quote(ticket_id, safe='')}"
    headers = {"Authorization": f"Bearer {config.secret('INTERNAL_API_KEY')}", "Accept": "application/json"}
    try:
        status, body = sender(url, headers)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise PagosUnavailable(str(exc)) from exc
    if status != 200:
        raise PagosUnavailable(f"pagos answered HTTP {status}")
    return json.loads(body)
