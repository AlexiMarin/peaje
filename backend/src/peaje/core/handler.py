"""Core service: runs in the parking lot's local network (Docker) or as a Lambda in the AWS demo.

Knows nothing about pey. Routes (entry and exit devices, Bearer station key):

- ``POST /tickets``  issue a signed ticket; returns the URL to print as QR.
- ``POST /exit``     the exit scanner sends the QR; answers whether to open the barrier.
- ``GET  /health``
"""

import hashlib
import hmac
import os

from peaje.common import apigw, config, log, tariff, ticket_token
from peaje.common.errors import ApiError
from peaje.common.router import Router
from peaje.core import pagos_client, store


def _require_station(event: dict) -> None:
    given = apigw.header(event, "authorization").removeprefix("Bearer ").strip()
    expected = config.secret("STATION_KEY")
    if not given or not hmac.compare_digest(hashlib.sha256(given.encode()).digest(),
                                            hashlib.sha256(expected.encode()).digest()):
        raise ApiError(401, "UNAUTHORIZED", "Invalid station key.")


def _station(body: dict, default: str) -> str:
    return str(body.get("stationId") or default)[:64]


def pagos_public_url() -> str:
    """Return the public URL of the pagos service, the host printed in the QR."""
    return os.environ.get("PAGOS_PUBLIC_URL", "").rstrip("/")


def create_ticket(event: dict) -> dict:
    """Issue a signed ticket. The printer prints ``qr`` with its native QR command."""
    _require_station(event)
    station_id = _station(apigw.json_body(event), "entrada-1")
    ticket = ticket_token.issue(config.ticket_signing_key(), store.now())
    store.get().create_ticket(ticket.ticket_id, ticket.entered_at, station_id)
    log.info("ticket issued", ticketId=ticket.ticket_id, stationId=station_id)
    return apigw.response(201, {
        "ticketId": ticket.ticket_id,
        "enteredAt": ticket.entered_at,
        "stationId": station_id,
        "qr": f"{pagos_public_url()}/t/{ticket.token}",
    })


def _deny(reason: str, ticket_id: str = "", **extra) -> dict:
    log.info("exit denied", reason=reason, ticketId=ticket_id, **extra)
    return apigw.response(200, {"open": False, "reason": reason, **extra})


def exit_gate(event: dict) -> dict:
    """Decide whether the barrier opens: free time, or paid and inside the grace period; one exit per ticket."""
    _require_station(event)
    body = apigw.json_body(event)
    station_id = _station(body, "salida-1")
    ticket = ticket_token.verify(config.ticket_signing_key(), ticket_token.token_from_qr(str(body.get("qr") or "")))
    if ticket is None:
        return _deny("invalid_ticket")

    current = store.now()
    due = tariff.amount_cents(config.tariff(), tariff.elapsed_minutes(ticket.entered_at, current))
    reason = "free"
    if due > 0:
        try:
            payment = pagos_client.payment_status(ticket.ticket_id)
        except pagos_client.PagosUnavailable as error:
            log.error("pagos unavailable", ticketId=ticket.ticket_id, detail=str(error))
            return _deny("pagos_unavailable", ticket.ticket_id)
        if payment.get("status") != "paid":
            return _deny("not_paid", ticket.ticket_id, amountCents=due)
        if current > int(payment.get("paidAt") or 0) + config.exit_grace_minutes() * 60:
            return _deny("grace_expired", ticket.ticket_id)
        reason = "paid"

    if not store.get().mark_used(ticket.ticket_id, ticket.entered_at, current, station_id):
        return _deny("already_used", ticket.ticket_id)
    log.info("exit allowed", ticketId=ticket.ticket_id, reason=reason, stationId=station_id)
    return apigw.response(200, {"open": True, "reason": reason, "ticketId": ticket.ticket_id})


router = Router({
    "POST /tickets": create_ticket,
    "POST /exit": exit_gate,
    "GET /health": lambda event: apigw.response(200, {"ok": True, "service": "core"}),
})
handler = router
