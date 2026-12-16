"""CoDi payment requests: pey sends the charge to the customer's phone and they accept it in their bank's app.

The phone number goes to pey and nowhere else: only a keyed hash is stored, to limit how many requests a number gets.
"""

import hashlib
import hmac
import re

from peaje.common import config, log
from peaje.common.ticket_token import Ticket
from peaje.pagos import pey, store

EXPIRATION_SECONDS = 360  # the minimum pey accepts
REPEAT_SECONDS = 30  # a double click does not send a second request
PHONE_LIMIT = 3
PHONE_WINDOW_SECONDS = 600
CHECK_EVERY_SECONDS = 15
PAGE_POLL_SECONDS = 3


class TooManyRequests(Exception):
    """The phone number already got too many requests."""


def normalize_phone(value: str) -> str | None:
    """Return the 10 digits of a Mexican phone number (with or without 52 or 521), or None."""
    digits = re.sub(r"\D", "", value)
    match = re.fullmatch(r"(?:521?)?(\d{10})", digits)
    return match.group(1) if match else None


def active_request(record: dict, now: int) -> bool:
    """Tell whether the customer can still accept the last request sent."""
    return bool(record.get("requestId")) and now - record["requestedAt"] < EXPIRATION_SECONDS


def send(ticket: Ticket, record: dict, phone: str, amount_cents: int, now: int) -> None:
    """Send the charge to a phone. Raises TooManyRequests or pey.PeyError."""
    phone_hash = hmac.new(config.ticket_signing_key(), b"peaje-phone" + phone.encode(), hashlib.sha256).hexdigest()
    if (active_request(record, now) and now - record["requestedAt"] < REPEAT_SECONDS
            and (record.get("requestPhoneHash"), record.get("requestAmountCents")) == (phone_hash, amount_cents)):
        return
    if store.get().count_phone_request(phone_hash, now // PHONE_WINDOW_SECONDS, PHONE_WINDOW_SECONDS) > PHONE_LIMIT:
        raise TooManyRequests

    request_id = pey.create_payment_request(
        amount_cents=amount_cents,
        phone=phone,
        concept="Estacionamiento Peaje",
        expiration=EXPIRATION_SECONDS,
        num_ref=str(int(ticket.ticket_id[:6], 16) % 10_000_000),
        metadata={"ticketId": ticket.ticket_id},
    )
    store.get().save_request(ticket.ticket_id, ticket.entered_at, request_id, amount_cents, phone_hash, now)
    log.info("codi request sent", ticketId=ticket.ticket_id, transactionId=request_id, amountCents=amount_cents)


def check(ticket_id: str, record: dict, now: int) -> dict:
    """Ask pey about a pending request, in case its webhook is late or lost. Returns the current record.

    Pages call this every few seconds; pey is only asked about every ``CHECK_EVERY_SECONDS``.
    """
    if record.get("status") != store.PENDING or not record.get("requestId"):
        return record
    waited = now - record["requestedAt"]
    if not CHECK_EVERY_SECONDS <= waited <= 2 * EXPIRATION_SECONDS or waited % CHECK_EVERY_SECONDS >= PAGE_POLL_SECONDS:
        return record
    try:
        transaction = pey.get_transaction(record["requestId"])
    except pey.PeyError as error:
        log.warning("pey check failed", ticketId=ticket_id, status=error.status, code=error.code)
        return record
    if transaction.get("status") != "PAID":
        return record
    apply_payment(ticket_id, record["requestId"], transaction.get("amount"), transaction.get("datePaid"), now)
    return store.get().get(ticket_id) or record


def apply_payment(ticket_id: str, transaction_id: str, amount, paid_at, now: int) -> str:
    """Mark a ticket as paid by a request. Idempotent; see ``store`` for the results."""
    result = store.get().mark_paid(ticket_id, transaction_id, round(float(amount or 0) * 100), {transaction_id},
                                   int(paid_at or now))
    if result == "extra_payment":
        log.warning("ticket paid twice, refund needed", ticketId=ticket_id, transactionIds=[transaction_id])
    return result


def ticket_of(payload: dict) -> str | None:
    """Return the ticket of a ``codi.pn.payment_received`` event: by its transaction, or by the metadata we sent."""
    ticket_id = store.get().ticket_of_request(str(payload.get("transactionId") or ""))
    if ticket_id:
        return ticket_id
    metadata = payload.get("metadata") or {}
    external = metadata.get("externalMetadata") or {}
    return str(external.get("ticketId") or metadata.get("ticketId") or "") or None
