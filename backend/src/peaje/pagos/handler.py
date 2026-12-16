"""Pagos service: everything that talks to pey. Needs internet; reachable from customers' phones and from pey.

In the AWS demo it is a Lambda; in production it can run as its own container (with a tunnel) or stay in the cloud.

- ``GET  /t/{token}``                 page the QR opens: fee and the phone number to charge; then waits for the payment.
- ``POST /t/{token}/pay``             quotes again and sends the CoDi charge to the customer's bank app.
- ``POST /t/{token}/qr``              quotes again and creates a CoDi QR to scan with any bank app.
- ``POST /webhooks/pey``              pey events (Standard Webhooks signature, idempotent by webhook-id).
- ``GET  /internal/tickets/{id}``     core asks whether a ticket is paid (Bearer internal key).
- ``/demo/tickets``                   tickets for the public demo page; off unless ``DEMO_ENABLED=1``.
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
from peaje.pagos import codi, demo, pages, pey, store, webhook_signing

PAID_EVENTS = {"codi.pn.payment_received", "codi.qr.payment_received"}


def public_base_url(event: dict) -> str:
    """Return the public URL of this service (the host printed in the QR)."""
    return apigw.base_url(event, os.environ.get("PUBLIC_BASE_URL", "").rstrip("/"))


def _ticket(event: dict) -> ticket_token.Ticket | None:
    return ticket_token.verify(config.ticket_signing_key(), apigw.path_parameter(event, "token"))


def _quote(ticket: ticket_token.Ticket, now: int) -> tuple[int, int]:
    """Return the minutes inside and the fee."""
    minutes = demo.simulated_minutes(ticket.ticket_id)
    if minutes is not None:
        return minutes, tariff.amount_cents(demo.schedule(), minutes)
    minutes = tariff.elapsed_minutes(ticket.entered_at, now)
    return minutes, tariff.amount_cents(config.tariff(), minutes)


def _not_found() -> dict:
    return apigw.html(404, pages.message("No reconocemos este boleto. Revisa que el QR sea el de tu boleto.", True))


def ticket_page(event: dict) -> dict:
    """Show what a ticket needs now: nothing (free), the form to pay, the wait for the bank app, or the receipt."""
    ticket = _ticket(event)
    if ticket is None:
        return _not_found()

    record = codi.check(ticket.ticket_id, store.get().get(ticket.ticket_id) or {}, int(time.time()))
    if record.get("status") == store.PAID:
        exit_until = record["paidAt"] + config.exit_grace_minutes() * 60
        amount = tariff.format_cents(record.get("paidAmountCents", 0))
        return apigw.html(200, pages.paid(ticket.entered_at, record["paidAt"], amount, exit_until))

    now = int(time.time())
    minutes, fee = _quote(ticket, now)
    if fee <= 0:
        return apigw.html(200, pages.free(ticket.entered_at, tariff.format_duration(minutes)))
    charge = tariff.charge_cents(fee, config.charge_divisor())
    # A request already sent keeps its amount even if the fee goes up meanwhile, so nobody is asked to pay twice. In the
    # demo the visitor moves the clock on purpose: a new amount needs a new request.
    sent = record.get("requestAmountCents")
    if (codi.active_request(record, now) and apigw.query_parameter(event, "volver") != "1"
            and (sent == charge or demo.simulated_minutes(ticket.ticket_id) is None)):
        image = store.get().qr_image(record["requestId"])
        return apigw.html(200, pages.qr(ticket.token, tariff.format_cents(sent), image) if image
                          else pages.waiting(ticket.token, tariff.format_cents(sent)))
    return _form(ticket, minutes, fee, charge)


def _form(ticket: ticket_token.Ticket, minutes: int, fee: int, charge: int, error: str = "", status: int = 200) -> dict:
    return apigw.html(status, pages.pending(ticket.token, ticket.entered_at, tariff.format_duration(minutes),
                                            tariff.format_cents(fee),
                                            tariff.format_cents(charge) if charge != fee else "", error))


def pay(event: dict) -> dict:
    """Send the current fee to the customer's phone as a CoDi request, and go back to the page that waits for it."""
    ticket = _ticket(event)
    if ticket is None:
        return _not_found()

    page = apigw.redirect(f"{public_base_url(event)}/t/{ticket.token}")
    now = int(time.time())
    minutes, fee = _quote(ticket, now)
    record = store.get().get(ticket.ticket_id) or {}
    if record.get("status") == store.PAID or fee <= 0:
        return page

    charge = tariff.charge_cents(fee, config.charge_divisor())
    phone = codi.normalize_phone(apigw.form_field(event, "phone"))
    if phone is None:
        return _form(ticket, minutes, fee, charge, "Escribe los 10 dígitos de tu celular.", 400)
    try:
        codi.send(ticket, record, phone, charge, now)
    except codi.TooManyRequests:
        return _form(ticket, minutes, fee, charge,
                     "Ya enviamos varias solicitudes a ese número. Espera unos minutos para pedir otra.", 429)
    except pey.PeyError as error:
        log.error("codi request failed", ticketId=ticket.ticket_id, status=error.status, code=error.code,
                  detail=error.message.replace(phone, "<phone>"))
        return _form(ticket, minutes, fee, charge,
                     "No pudimos enviar la solicitud. Revisa que tengas CoDi activo con ese número e intenta de nuevo.",
                     502)
    return page


def pay_with_qr(event: dict) -> dict:
    """Create a CoDi QR with the current fee, and go back to the page that shows it and waits for the payment."""
    ticket = _ticket(event)
    if ticket is None:
        return _not_found()

    page = apigw.redirect(f"{public_base_url(event)}/t/{ticket.token}")
    now = int(time.time())
    minutes, fee = _quote(ticket, now)
    record = store.get().get(ticket.ticket_id) or {}
    if record.get("status") == store.PAID or fee <= 0:
        return page

    charge = tariff.charge_cents(fee, config.charge_divisor())
    try:
        codi.create_qr(ticket, record, charge, now)
    except codi.TooManyRequests:
        return _form(ticket, minutes, fee, charge, "Ya creamos varios QR para este boleto. Espera unos minutos.", 429)
    except pey.PeyError as error:
        log.error("codi qr failed", ticketId=ticket.ticket_id, status=error.status, code=error.code,
                  detail=error.message)
        return _form(ticket, minutes, fee, charge, "No pudimos crear el QR. Intenta de nuevo.", 502)
    return page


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
    ticket_id = codi.ticket_of(payload) if event_type in PAID_EVENTS and payload.get("transactionId") else None
    result = "ignored"
    if ticket_id and ticket_token.is_ticket_id(ticket_id):
        result = codi.apply_payment(ticket_id, str(payload["transactionId"]), payload.get("amount"),
                                    payload.get("datePaid"), int(time.time()))
    store.get().mark_webhook_seen(webhook_id, event_type)
    log.info("webhook processed", webhookId=webhook_id, type=event_type, result=result, ticketId=ticket_id,
             transactionId=payload.get("transactionId"))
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
        "POST /t/{token}/qr": pay_with_qr,
        "POST /webhooks/pey": pey_webhook,
        "GET /internal/tickets/{ticketId}": ticket_status,
        "POST /demo/tickets": demo.create,
        "POST /demo/tickets/{token}": demo.set_minutes,
        "GET /demo/tickets/{token}": demo.status,
        "GET /health": lambda event: apigw.response(200, {"ok": True, "service": "pagos"}),
    },
    on_error=lambda event: apigw.html(500, pages.message("Algo salió mal. Intenta de nuevo en un momento.", True))
    if event.get("routeKey", "").startswith(("GET /t/", "POST /t/")) else
    apigw.response(500, {"error": {"code": "INTERNAL_ERROR", "message": "Unexpected error."}}),
)
handler = router
