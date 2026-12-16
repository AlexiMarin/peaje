import time

import pytest

from peaje.common import config, ticket_token

from conftest import PAGOS_URL, STATION_KEY, core, pagos, request, signed_webhook

STATION = {"authorization": f"Bearer {STATION_KEY}"}


def issue(minutes_ago=0):
    """Issue a ticket at core, optionally back-dated (signed with the real key, like a ticket printed earlier)."""
    if not minutes_ago:
        status, body = request(core.router, "POST", "/tickets", {"stationId": "entrada-1"}, STATION)
        assert status == 201
        return body["qr"].rsplit("/t/", 1)[1], body
    ticket = ticket_token.issue(config.ticket_signing_key(), int(time.time()) - minutes_ago * 60)
    return ticket.token, {"ticketId": ticket.ticket_id, "qr": f"{PAGOS_URL}/t/{ticket.token}"}


def page(token, query=""):
    status, answer = request(pagos.router, "GET", f"/t/{token}{query}")
    return status, answer["body"]


def click_pay(token):
    return request(pagos.router, "POST", f"/t/{token}/pay")


def exit_gate(qr, headers=STATION):
    return request(core.router, "POST", "/exit", {"qr": qr, "stationId": "salida-1"}, headers)


def paid_event(ticket_id, link_id="01LINK00000001", transaction_id="01TX1", amount=40):
    return {
        "type": "payment_link.status_updated", "paymentLinkId": link_id, "status": "PAID",
        "clientReferenceId": ticket_id, "remainingAmount": 0,
        "transactions": [{"transactionId": transaction_id, "paymentMethod": "CODI", "amount": amount,
                          "datePaid": int(time.time())}],
    }


# --- core ------------------------------------------------------------------------------------

def test_issue_ticket(env):
    token, body = issue()
    assert body["qr"] == f"{PAGOS_URL}/t/{token}"
    assert ticket_token.verify(config.ticket_signing_key(), token).ticket_id == body["ticketId"]


@pytest.mark.parametrize("headers", [{}, {"authorization": "Bearer wrong"}])
def test_station_key_is_required(env, headers):
    assert request(core.router, "POST", "/tickets", {}, headers)[0] == 401
    assert exit_gate("x", headers)[0] == 401


def test_exit_free_ticket_once(env, pagos_in_process):
    token, body = issue(minutes_ago=5)
    assert exit_gate(body["qr"])[1] == {"open": True, "reason": "free", "ticketId": body["ticketId"]}
    assert exit_gate(body["qr"])[1]["reason"] == "already_used"
    assert pagos_in_process == []  # free tickets never leave the local network


def test_exit_unpaid_and_invalid(env):
    token, body = issue(minutes_ago=70)
    assert exit_gate(body["qr"])[1] == {"open": False, "reason": "not_paid", "amountCents": 4000}
    assert exit_gate(f"{PAGOS_URL}/t/forged")[1]["reason"] == "invalid_ticket"


# --- pagos -----------------------------------------------------------------------------------

def test_page_inside_free_minutes(env, fake_pey):
    token, _ = issue(minutes_ago=5)
    status, html = page(token)
    assert status == 200 and "$0.00" in html and "Pagar" not in html
    assert click_pay(token)[0] == 303 and fake_pey.calls == []


def test_page_shows_fee_and_pay_button(env):
    token, _ = issue(minutes_ago=70)
    status, html = page(token)
    assert status == 200 and "$40.00" in html and "1 h 10 min" in html
    assert f'action="/t/{token}/pay"' in html


@pytest.mark.parametrize("token", ["forged", "A" * 44])
def test_unknown_or_forged_ticket(env, token):
    status, html = page(token)
    assert status == 404 and "No reconocemos" in html


def test_full_flow(env, fake_pey):
    token, body = issue(minutes_ago=70)
    ticket_id = body["ticketId"]

    status, answer = click_pay(token)
    assert status == 303 and answer["headers"]["Location"] == "https://app.pey.mx/payment-link/01LINK00000001"
    link = fake_pey.links()[0]
    assert link["amount"] == 40.0 and link["clientReferenceId"] == ticket_id
    assert link["successUrl"] == f"{PAGOS_URL}/t/{token}?pagado=1" and link["backUrl"] == f"{PAGOS_URL}/t/{token}"

    status, html = page(token, "?pagado=1")
    assert "confirmando" in html and 'http-equiv="refresh"' in html

    status, result = signed_webhook(paid_event(ticket_id))
    assert status == 200 and result["result"] == "paid"
    status, html = page(token)
    assert "Pagado" in html and "$40.00" in html and "para salir" in html

    assert click_pay(token)[1]["headers"]["Location"] == f"{PAGOS_URL}/t/{token}"
    assert len(fake_pey.links()) == 1

    assert exit_gate(body["qr"])[1] == {"open": True, "reason": "paid", "ticketId": ticket_id}
    assert exit_gate(body["qr"])[1]["reason"] == "already_used"


def test_exit_after_grace_period(env, fake_pey, monkeypatch):
    token, body = issue(minutes_ago=70)
    click_pay(token)
    signed_webhook(paid_event(body["ticketId"]))
    monkeypatch.setenv("EXIT_GRACE_MINUTES", "-1")
    assert exit_gate(body["qr"])[1]["reason"] == "grace_expired"


def test_link_is_reused_while_amount_does_not_change(env, fake_pey):
    token, _ = issue(minutes_ago=70)
    first = click_pay(token)[1]["headers"]["Location"]
    second = click_pay(token)[1]["headers"]["Location"]
    assert first == second and len(fake_pey.links()) == 1


def test_pey_error_shows_retry_page(env, fake_pey):
    token, _ = issue(minutes_ago=70)
    fake_pey.fail_next = 400
    status, answer = click_pay(token)
    assert status == 502 and "Intenta de nuevo" in answer["body"]


def test_webhook_is_idempotent(env, fake_pey):
    token, body = issue(minutes_ago=70)
    click_pay(token)
    payload = paid_event(body["ticketId"])
    assert signed_webhook(payload, webhook_id="same")[1]["result"] == "paid"
    assert signed_webhook(payload, webhook_id="same")[1]["duplicate"] is True
    assert signed_webhook(payload, webhook_id="other")[1]["result"] == "already_paid"


def test_second_payment_is_flagged_for_refund(env, fake_pey):
    token, body = issue(minutes_ago=70)
    click_pay(token)
    signed_webhook(paid_event(body["ticketId"], transaction_id="01TX1"), webhook_id="m1")
    assert signed_webhook(paid_event(body["ticketId"], "01LINK2", "01TX2"), webhook_id="m2")[1]["result"] == "extra_payment"


def test_webhook_rejects_bad_signature_and_old_timestamp(env, fake_pey):
    token, body = issue(minutes_ago=70)
    click_pay(token)
    assert signed_webhook(paid_event(body["ticketId"]), secret="whsec_QUJDREVGR0hJSktMTU5PUA==")[0] == 401
    assert signed_webhook(paid_event(body["ticketId"]), timestamp=int(time.time()) - 3600)[0] == 401
    assert "Pagado" not in page(token)[1]


@pytest.mark.parametrize("change", [{"status": "PENDING"}, {"clientReferenceId": "order-1"},
                                    {"type": "codi.qr.payment_received"}])
def test_webhook_ignores_other_events(env, change):
    token, body = issue(minutes_ago=70)
    status, result = signed_webhook({**paid_event(body["ticketId"]), **change})
    assert status == 200 and result["result"] == "ignored"


def test_webhook_for_unknown_ticket(env):
    assert signed_webhook(paid_event("ab" * 12))[1]["result"] == "unknown_ticket"


def test_internal_status_requires_key(env):
    assert request(pagos.router, "GET", f"/internal/tickets/{'ab' * 12}", headers={})[0] == 401
