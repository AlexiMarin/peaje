"""Pagos service: everything that talks to pey. Needs internet; reachable from customers' phones and from pey.

In the AWS demo it is a Lambda; in production it can run as its own container (with a tunnel) or stay in the cloud.

- ``GET  /t/{token}``                 page the QR opens: time, fee and the "Pagar" button.
- ``POST /t/{token}/pay``             quotes again, creates the pey payment link and redirects to it (303).
- ``POST /webhooks/pey``              pey events (Standard Webhooks signature, idempotent by webhook-id).
- ``GET  /internal/tickets/{id}``     core asks whether a ticket is paid (Bearer internal key).
- ``GET  /health``
"""

import hashlib
import hmac
import json
import os
import time

from peaje.common import apigw, config, log, tariff, ticket_token
from peaje.common.errors import ApiError
from peaje.common.router import Router
from peaje.pagos import pages, pey, store, webhook_signing

LINK_UPDATED = "payment_link.status_updated"


def public_base_url(event: dict) -> str:
    """Return the public URL of this service (the host printed in the QR)."""
    return apigw.base_url(event, os.environ.get("PUBLIC_BASE_URL", "").rstrip("/"))


def link_reuse_seconds() -> int:
    """Return how long a payment link is reused while the amount does not change."""
    return int(os.environ.get("LINK_REUSE_MINUTES", "10")) * 60


def _ticket(event: dict) -> ticket_token.Ticket | None:
    return ticket_token.verify(config.ticket_signing_key(), apigw.path_parameter(event, "token"))


def _not_found() -> dict:
    return apigw.html(404, pages.message("No reconocemos este boleto. Revisa que el QR sea el de tu boleto.", True))


def ticket_page(event: dict) -> dict:
    """Show the fee of a ticket, or that it is paid."""
    ticket = _ticket(event)
    if ticket is None:
        return _not_found()

    record = store.get().get(ticket.ticket_id) or {}
    if record.get("status") == store.PAID:
        exit_until = record["paidAt"] + config.exit_grace_minutes() * 60
        amount = tariff.format_cents(record.get("paidAmountCents", 0))
        return apigw.html(200, pages.paid(ticket.entered_at, record["paidAt"], amount, exit_until))

    minutes = tariff.elapsed_minutes(ticket.entered_at, int(time.time()))
    amount = tariff.amount_cents(config.tariff(), minutes)
    duration = tariff.format_duration(minutes)
    if amount <= 0:
        return apigw.html(200, pages.free(ticket.entered_at, duration))
    confirming = apigw.query_parameter(event, "pagado") == "1"
    return apigw.html(200, pages.pending(ticket.token, ticket.entered_at, duration, tariff.format_cents(amount),
                                         confirming))


def pay(event: dict) -> dict:
    """Create (or reuse) the pey payment link for the current fee and send the browser there."""
    ticket = _ticket(event)
    if ticket is None:
        return _not_found()

    page = f"{public_base_url(event)}/t/{ticket.token}"
    now = int(time.time())
    amount = tariff.amount_cents(config.tariff(), tariff.elapsed_minutes(ticket.entered_at, now))
    record = store.get().get(ticket.ticket_id) or {}
    if record.get("status") == store.PAID or amount <= 0:
        return apigw.redirect(page)

    # Reloads and double clicks reuse the link while the amount is the same and the link is recent.
    if (record.get("linkUrl") and record.get("linkAmountCents") == amount
            and now - int(record.get("linkCreatedAt") or 0) < link_reuse_seconds()):
        return apigw.redirect(record["linkUrl"])

    try:
        link = pey.create_payment_link(
            amount_cents=amount,
            success_url=f"{page}?pagado=1",
            back_url=page,
            client_reference_id=ticket.ticket_id,
            metadata={"ticketId": ticket.ticket_id, "enteredAt": ticket.entered_at, "amountCents": amount},
        )
    except pey.PeyError as error:
        log.error("pey payment link failed", ticketId=ticket.ticket_id, status=error.status, code=error.code,
                  detail=error.message)
        return apigw.html(502, pages.message("No pudimos abrir el pago en este momento. Intenta de nuevo.", True))

    if not store.get().save_link(ticket.ticket_id, ticket.entered_at, link["id"], link["url"], amount, now):
        return apigw.redirect(page)  # paid meanwhile
    log.info("payment link created", ticketId=ticket.ticket_id, paymentLinkId=link["id"], amountCents=amount)
    return apigw.redirect(link["url"])


def apply_payment_link_event(payload: dict) -> str:
    """Apply a ``payment_link.status_updated`` event."""
    ticket_id = str(payload.get("clientReferenceId") or "")
    if str(payload.get("status") or "").lower() != "paid" or not ticket_token.is_ticket_id(ticket_id):
        return "ignored"
    transactions = payload.get("transactions") or []
    transaction_ids = {str(t["transactionId"]) for t in transactions if t.get("transactionId")}
    if not transaction_ids:
        log.warning("paid link without transactions", ticketId=ticket_id, paymentLinkId=payload.get("paymentLinkId"))
        return "ignored"
    amount_cents = round(sum(float(t.get("amount") or 0) for t in transactions) * 100)
    paid_at = max((int(t.get("datePaid") or 0) for t in transactions), default=0) or int(time.time())
    result = store.get().mark_paid(ticket_id, str(payload.get("paymentLinkId") or ""), amount_cents,
                                   transaction_ids, paid_at)
    if result == "extra_payment":
        log.warning("ticket paid twice, refund needed", ticketId=ticket_id, transactionIds=sorted(transaction_ids))
    return result


def pey_webhook(event: dict) -> dict:
    """Verify, deduplicate and apply a pey event. Errors answer 5xx so pey retries the delivery."""
    body = apigw.raw_body(event)
    headers = {name: apigw.header(event, name) for name in ("webhook-id", "webhook-timestamp", "webhook-signature")}
    if not webhook_signing.verify_standard_webhook(config.secret("PEY_WEBHOOK_SECRET"), headers, body):
        log.warning("invalid webhook signature", webhookId=headers["webhook-id"])
        raise ApiError(401, "INVALID_SIGNATURE", "Invalid signature.")

    webhook_id = headers["webhook-id"]
    if store.get().webhook_seen(webhook_id):
        return apigw.response(200, {"received": True, "duplicate": True})
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise ApiError(400, "INVALID_JSON", "Invalid payload.") from exc

    event_type = str(payload.get("type") or "")
    result = apply_payment_link_event(payload) if event_type == LINK_UPDATED else "ignored"
    store.get().mark_webhook_seen(webhook_id, event_type)
    log.info("webhook processed", webhookId=webhook_id, type=event_type, result=result,
             ticketId=payload.get("clientReferenceId"), paymentLinkId=payload.get("paymentLinkId"))
    return apigw.response(200, {"received": True, "result": result})


def ticket_status(event: dict) -> dict:
    """Tell core whether a ticket is paid."""
    given = apigw.header(event, "authorization").removeprefix("Bearer ").strip()
    expected = config.secret("INTERNAL_API_KEY")
    if not given or not hmac.compare_digest(hashlib.sha256(given.encode()).digest(),
                                            hashlib.sha256(expected.encode()).digest()):
        raise ApiError(401, "UNAUTHORIZED", "Invalid internal key.")
    ticket_id = apigw.path_parameter(event, "ticketId")
    if not ticket_token.is_ticket_id(ticket_id):
        raise ApiError(400, "INVALID_TICKET", "Invalid ticket id.")
    record = store.get().get(ticket_id) or {}
    return apigw.response(200, {"ticketId": ticket_id, "status": record.get("status", "none"),
                                "paidAt": record.get("paidAt")})


router = Router(
    {
        "GET /t/{token}": ticket_page,
        "POST /t/{token}/pay": pay,
        "POST /webhooks/pey": pey_webhook,
        "GET /internal/tickets/{ticketId}": ticket_status,
        "GET /health": lambda event: apigw.response(200, {"ok": True, "service": "pagos"}),
    },
    on_error=lambda event: apigw.html(500, pages.message("Algo salió mal. Intenta de nuevo en un momento.", True))
    if event.get("routeKey", "").startswith(("GET /t/", "POST /t/")) else
    apigw.response(500, {"error": {"code": "INTERNAL_ERROR", "message": "Unexpected error."}}),
)
handler = router
