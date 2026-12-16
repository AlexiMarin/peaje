import pytest
from test_flow import STATION, click_pay, issue, paid_event

from conftest import core, pagos, request, signed_webhook


@pytest.fixture
def demo_env(env, monkeypatch):
    monkeypatch.setenv("DEMO_ENABLED", "1")
    monkeypatch.setenv("CHARGE_DIVISOR", "1000")
    monkeypatch.setenv("TARIFF_FREE_MINUTES", "0")  # the stations charge from the first minute


def new_ticket():
    status, ticket = request(pagos.router, "POST", "/demo/tickets")
    assert status == 201
    return ticket


def set_minutes(token, minutes):
    return request(pagos.router, "POST", f"/demo/tickets/{token}", {"minutes": minutes})


def test_demo_flow(demo_env, fake_pey):
    ticket = new_ticket()
    path = f"/t/{ticket['token']}"
    assert set_minutes(ticket["token"], 15)[0] == 200
    assert "$0.00" in request(pagos.router, "GET", path)[1]["body"]  # still free

    for minutes, charge in ((30, 0.02), (230, 0.08)):  # the same QR follows the simulated clock
        set_minutes(ticket["token"], minutes)
        assert f"Pagar ${charge:.2f} con CoDi" in request(pagos.router, "GET", path)[1]["body"]
        assert click_pay(ticket["token"])[0] == 303
        assert fake_pey.requests()[-1]["amount"] == charge
        assert "app de tu banco y acepta" in request(pagos.router, "GET", path)[1]["body"]

    status = f"/demo/tickets/{ticket['token']}"
    assert request(pagos.router, "GET", status)[1]["status"] == "pending"
    signed_webhook(paid_event(ticket["ticketId"], amount=0.08))
    assert request(pagos.router, "GET", status)[1] == {"status": "paid", "paidAmountCents": 8}


@pytest.mark.parametrize("minutes", [-1, 10**6, "70", 1.5, True, None])
def test_invalid_minutes(demo_env, minutes):
    assert set_minutes(new_ticket()["token"], minutes)[0] == 400


def test_ordinary_tickets_cannot_change_their_time(demo_env):
    token = request(core.router, "POST", "/tickets", {}, STATION)[1]["qr"].rsplit("/t/", 1)[1]
    assert set_minutes(token, 0)[0] == 404
    assert request(pagos.router, "GET", f"/demo/tickets/{token}")[0] == 404


def test_demo_is_off_by_default(env):
    token, _ = issue()
    assert request(pagos.router, "POST", "/demo/tickets")[0] == 404
    assert set_minutes(token, 0)[0] == 404
    assert request(pagos.router, "GET", f"/demo/tickets/{token}")[0] == 404
