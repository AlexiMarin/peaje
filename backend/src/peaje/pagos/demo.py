"""Tickets for the public demo page: real tickets whose elapsed time is set by the visitor instead of the clock.

Only for demos (``DEMO_ENABLED=1``). Anyone can get a valid ticket from here, so it must stay off in a real parking lot.

- ``POST /demo/tickets``           issue a ticket.
- ``POST /demo/tickets/{token}``   set how many minutes it has been inside: ``{"minutes": 70}``.
- ``GET  /demo/tickets/{token}``   tell the page whether it was paid.
"""

import os
import time
from dataclasses import replace

from peaje.common import apigw, config, tariff, ticket_token
from peaje.common.errors import ApiError
from peaje.pagos import codi, store

FREE_MINUTES = 15  # the demo page explains this fee schedule, whatever the stations use
MAX_MINUTES = 7 * tariff.MINUTES_PER_DAY


def enabled() -> bool:
    """Tell whether the demo routes work."""
    return os.environ.get("DEMO_ENABLED", "") == "1"


def simulated_minutes(ticket_id: str) -> int | None:
    """Return the minutes set by the visitor, or None for an ordinary ticket."""
    return store.get().demo_minutes(ticket_id) if enabled() else None


def schedule() -> tariff.Tariff:
    """Return the fee schedule of demo tickets."""
    return replace(config.tariff(), free_minutes=FREE_MINUTES)


def _require_enabled() -> None:
    if not enabled():
        raise ApiError(404, "NOT_FOUND", "Not found.")


def _demo_ticket(event: dict) -> ticket_token.Ticket:
    ticket = ticket_token.verify(config.ticket_signing_key(), apigw.path_parameter(event, "token"))
    if ticket is None or simulated_minutes(ticket.ticket_id) is None:
        raise ApiError(404, "NOT_FOUND", "Not a demo ticket.")
    return ticket


def create(event: dict) -> dict:
    """Issue a demo ticket that has just arrived."""
    _require_enabled()
    ticket = ticket_token.issue(config.ticket_signing_key(), int(time.time()))
    store.get().save_demo_minutes(ticket.ticket_id, 0)
    return apigw.response(201, {"ticketId": ticket.ticket_id, "token": ticket.token, "enteredAt": ticket.entered_at,
                                "chargeDivisor": config.charge_divisor()})


def set_minutes(event: dict) -> dict:
    """Move the simulated clock of a demo ticket. Ordinary tickets are rejected."""
    _require_enabled()
    ticket = _demo_ticket(event)
    minutes = apigw.json_body(event).get("minutes")
    if type(minutes) is not int or not 0 <= minutes <= MAX_MINUTES:
        raise ApiError(400, "INVALID_MINUTES", f"minutes must be an integer from 0 to {MAX_MINUTES}.")
    store.get().save_demo_minutes(ticket.ticket_id, minutes)
    return apigw.response(200, {"minutes": minutes})


def status(event: dict) -> dict:
    """Return the payment status of a demo ticket."""
    _require_enabled()
    ticket_id = _demo_ticket(event).ticket_id
    record = codi.check(ticket_id, store.get().get(ticket_id) or {}, int(time.time()))
    return apigw.response(200, {"status": record.get("status", "none"),
                                "paidAmountCents": record.get("paidAmountCents")})
