import time
from urllib.parse import urlencode

import pytest

from peaje.common import config, ticket_token
from peaje.pagos import codi, store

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


def click_pay(token, phone="664 123 4567"):
    return request(pagos.router, "POST", f"/t/{token}/pay", body=urlencode({"phone": phone}))


def exit_gate(qr, headers=STATION):
    return request(core.router, "POST", "/exit", {"qr": qr, "stationId": "salida-1"}, headers)


def paid_event(ticket_id, transaction_id="01PN00000001", amount=40):
    return {
        "type": "codi.pn.payment_received", "transactionId": transaction_id, "amount": amount,
        "datePaid": int(time.time()), "metadata": {"externalMetadata": {"ticketId": ticket_id}},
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


@pytest.mark.parametrize(("minutes_ago", "fee", "charge"), [(30, "$20.00", 0.02), (230, "$80.00", 0.08)])
def test_charge_is_scaled_down(env, fake_pey, monkeypatch, minutes_ago, fee, charge):
    monkeypatch.setenv("CHARGE_DIVISOR", "1000")
    token, _ = issue(minutes_ago=minutes_ago)
    html = page(token)[1]
    assert fee in html and f"Pagar ${charge:.2f} con CoDi" in html
    click_pay(token)
    assert [sent["amount"] for sent in fake_pey.requests()] == [charge]


def test_page_shows_fee_and_phone_form(env, fake_pey):
    token, _ = issue(minutes_ago=70)
    status, html = page(token)
    assert status == 200 and "$40.00" in html and "1 h 10 min" in html
    assert f'action="/t/{token}/pay"' in html and 'name="phone"' in html
    assert fake_pey.calls == []


@pytest.mark.parametrize("token", ["forged", "A" * 44])
def test_unknown_or_forged_ticket(env, token):
    status, html = page(token)
    assert status == 404 and "No reconocemos" in html


def test_full_flow(env, fake_pey):
    token, body = issue(minutes_ago=70)
    ticket_id = body["ticketId"]

    status, answer = click_pay(token)
    assert status == 303 and answer["headers"]["Location"] == f"{PAGOS_URL}/t/{token}"
    sent = fake_pey.requests()[0]
    assert sent["amount"] == 40.0 and sent["phoneNumber"] == "6641234567"
    assert sent["metadata"] == {"ticketId": ticket_id} and sent["expiration"] >= 360

    html = page(token)[1]
    assert "app de tu banco" in html and 'http-equiv="refresh"' in html
    assert 'name="phone"' in page(token, "?volver=1")[1]  # use another number

    event = {**paid_event("ignored"), "metadata": {}}  # found by its transaction
    status, result = signed_webhook(event)
    assert status == 200 and result["result"] == "paid"
    html = page(token)[1]
    assert "Pagado" in html and "$40.00" in html and "para salir" in html

    click_pay(token)
    assert len(fake_pey.requests()) == 1

    assert exit_gate(body["qr"])[1] == {"open": True, "reason": "paid", "ticketId": ticket_id}
    assert exit_gate(body["qr"])[1]["reason"] == "already_used"


@pytest.mark.parametrize("phone", ["6641234567", "+52 664 123 4567", "5216641234567", "(664) 123-4567"])
def test_phone_formats(env, fake_pey, phone):
    click_pay(issue(minutes_ago=70)[0], phone)
    assert fake_pey.requests()[0]["phoneNumber"] == "6641234567"


@pytest.mark.parametrize("phone", ["", "123", "16641234567", "66412345678", "abc"])
def test_invalid_phone(env, fake_pey, phone):
    status, answer = click_pay(issue(minutes_ago=70)[0], phone)
    assert status == 400 and "10 dígitos" in answer["body"] and fake_pey.calls == []


def test_a_phone_gets_few_requests(env, fake_pey, monkeypatch):
    monkeypatch.setattr(codi, "PHONE_WINDOW_SECONDS", 10**9)  # never crosses a window during the test
    statuses = [click_pay(issue(minutes_ago=70)[0])[0] for _ in range(5)]
    assert statuses == [303, 303, 303, 429, 429] and len(fake_pey.requests()) == 3
    assert click_pay(issue(minutes_ago=70)[0], "5512345678")[0] == 303


def test_phone_is_not_stored(env, fake_pey, capsys):
    token, body = issue(minutes_ago=70)
    click_pay(token)
    assert "6641234567" not in str(store.get().get(body["ticketId"])) + capsys.readouterr().out


def test_request_keeps_its_amount_when_the_fee_goes_up(env, fake_pey, monkeypatch):
    token, _ = issue(minutes_ago=70)
    click_pay(token)
    monkeypatch.setenv("TARIFF_FRACTION_CENTS", "3000")
    html = page(token)[1]
    assert "$40.00" in html and 'name="phone"' not in html


def test_expired_request_shows_the_form_again(env, fake_pey, monkeypatch):
    token, _ = issue(minutes_ago=70)
    click_pay(token)
    monkeypatch.setattr(codi, "EXPIRATION_SECONDS", 0)
    assert 'name="phone"' in page(token)[1]


def test_payment_is_found_without_webhook(env, fake_pey, monkeypatch):
    token, body = issue(minutes_ago=70)
    click_pay(token)
    monkeypatch.setattr(codi, "CHECK_EVERY_SECONDS", 1)
    time.sleep(1.1)
    assert "Pagado" not in page(token)[1]
    fake_pey.transactions["01PN00000001"] = {"status": "PAID", "amount": 40, "datePaid": int(time.time())}
    assert "Pagado" in page(token)[1]
    assert signed_webhook(paid_event(body["ticketId"]))[1]["result"] == "already_paid"  # the webhook arrives later


def test_exit_after_grace_period(env, fake_pey, monkeypatch):
    token, body = issue(minutes_ago=70)
    click_pay(token)
    signed_webhook(paid_event(body["ticketId"]))
    monkeypatch.setenv("EXIT_GRACE_MINUTES", "-1")
    assert exit_gate(body["qr"])[1]["reason"] == "grace_expired"


def test_double_click_sends_one_request(env, fake_pey):
    token, _ = issue(minutes_ago=70)
    assert click_pay(token)[0] == click_pay(token)[0] == 303
    assert len(fake_pey.requests()) == 1


def test_pey_error_shows_retry_page(env, fake_pey):
    token, _ = issue(minutes_ago=70)
    fake_pey.fail_next = 400
    status, answer = click_pay(token)
    assert status == 502 and "intenta de nuevo" in answer["body"]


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
    signed_webhook(paid_event(body["ticketId"]), webhook_id="m1")
    assert signed_webhook(paid_event(body["ticketId"], "01PN2"), webhook_id="m2")[1]["result"] == "extra_payment"


def click_qr(token):
    return request(pagos.router, "POST", f"/t/{token}/qr", body="")


def qr_event(ticket_id, qr_id="qr00000001", transaction_id="01QR1"):
    return {**paid_event(ticket_id, transaction_id), "type": "codi.qr.payment_received", "codiQrId": qr_id}


def test_pay_with_codi_qr(env, fake_pey):
    token, body = issue(minutes_ago=70)
    assert f'action="/t/{token}/qr"' in page(token)[1]
    status, answer = click_qr(token)
    assert status == 303 and answer["headers"]["Location"] == f"{PAGOS_URL}/t/{token}"
    sent = fake_pey.qrs()[0]
    assert sent["amount"] == 40.0 and sent["generateImage"] and sent["expiration"] >= 360
    assert sent["metadata"] == {"ticketId": body["ticketId"]}

    status, answer = request(pagos.router, "GET", f"/t/{token}")
    assert 'src="data:image/png;base64,aW1n"' in answer["body"] and "$40.00" in answer["body"]
    assert 'http-equiv="refresh"' in answer["body"]
    assert "img-src data:" in answer["headers"]["Content-Security-Policy"]

    event = {**qr_event("ignored"), "metadata": {}}  # found by the id of the QR
    assert signed_webhook(event)[1]["result"] == "paid"
    assert "Pagado" in page(token)[1]
    click_qr(token)
    assert len(fake_pey.qrs()) == 1
    assert exit_gate(body["qr"])[1]["reason"] == "paid"


def test_qr_payment_is_found_without_webhook(env, fake_pey, monkeypatch):
    token, body = issue(minutes_ago=70)
    click_qr(token)
    monkeypatch.setattr(codi, "CHECK_EVERY_SECONDS", 1)
    time.sleep(1.1)
    assert "Pagado" not in page(token)[1]
    fake_pey.transactions["qr00000001"] = [{"id": "01QR1", "status": "PAID", "amount": 40,
                                            "datePaid": int(time.time())}]
    assert "Pagado" in page(token)[1]
    assert signed_webhook(qr_event(body["ticketId"]))[1]["result"] == "already_paid"
    assert signed_webhook(qr_event(body["ticketId"], transaction_id="01QR2"), webhook_id="m2")[1]["result"] \
        == "extra_payment"  # a QR can be paid twice


def test_qr_is_reused_and_limited(env, fake_pey, monkeypatch):
    monkeypatch.setattr(codi, "PHONE_WINDOW_SECONDS", 10**9)
    token, _ = issue(minutes_ago=70)
    assert click_qr(token)[0] == click_qr(token)[0] == 303
    assert len(fake_pey.qrs()) == 1
    monkeypatch.setattr(codi, "EXPIRATION_SECONDS", 0)
    assert [click_qr(token)[0] for _ in range(6)] == [303] * 4 + [429] * 2


def test_change_between_qr_and_phone(env, fake_pey):
    token, _ = issue(minutes_ago=70)
    click_qr(token)
    assert 'name="phone"' in page(token, "?volver=1")[1]
    click_pay(token)
    html = page(token)[1]
    assert "acepta el cobro" in html and "data:image" not in html
    click_qr(token)
    assert "data:image" in page(token)[1]


def test_qr_errors(env, fake_pey):
    assert click_qr("nope")[0] == 404
    token, _ = issue(minutes_ago=70)
    fake_pey.fail_next = 400
    status, answer = click_qr(token)
    assert status == 502 and "No pudimos crear el QR" in answer["body"]


def test_webhook_rejects_bad_signature_and_old_timestamp(env, fake_pey):
    token, body = issue(minutes_ago=70)
    click_pay(token)
    assert signed_webhook(paid_event(body["ticketId"]), secret="whsec_QUJDREVGR0hJSktMTU5PUA==")[0] == 401
    assert signed_webhook(paid_event(body["ticketId"]), timestamp=int(time.time()) - 3600)[0] == 401
    assert "Pagado" not in page(token, "?volver=1")[1]


@pytest.mark.parametrize("change", [{"metadata": {"ticketId": "order-1"}}, {"metadata": {}},
                                    {"type": "payment_link.status_updated"}])
def test_webhook_ignores_other_events(env, change):
    token, body = issue(minutes_ago=70)
    status, result = signed_webhook({**paid_event(body["ticketId"]), **change})
    assert status == 200 and result["result"] == "ignored"


def test_webhook_for_unknown_ticket(env):
    assert signed_webhook(paid_event("ab" * 12))[1]["result"] == "unknown_ticket"


def test_internal_status_requires_key(env):
    assert request(pagos.router, "GET", f"/internal/tickets/{'ab' * 12}", headers={})[0] == 401
