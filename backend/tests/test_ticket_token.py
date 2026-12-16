import pytest

from peaje.common import ticket_token

KEY = b"k"


def test_round_trip():
    ticket = ticket_token.issue(KEY, 1_800_000_000)
    assert len(ticket.token) == 44
    assert ticket_token.verify(KEY, ticket.token) == ticket
    assert ticket_token.is_ticket_id(ticket.ticket_id)


def test_wrong_key_is_rejected():
    assert ticket_token.verify(b"other", ticket_token.issue(KEY, 1).token) is None


def test_tampered_entry_time_is_rejected():
    import base64

    token = ticket_token.issue(KEY, 1_800_000_000).token
    raw = bytearray(base64.urlsafe_b64decode(token + "="))
    raw[13] ^= 0x01  # inside the entry time
    forged = base64.urlsafe_b64encode(bytes(raw)).decode().rstrip("=")
    assert ticket_token.verify(KEY, forged) is None


@pytest.mark.parametrize("token", ["", "abc", "!!!!", "a" * 200])
def test_garbage(token):
    assert ticket_token.verify(KEY, token) is None


@pytest.mark.parametrize("qr", ["https://x.example/t/TOKEN", "https://x.example/t/TOKEN?pagado=1", "TOKEN", " TOKEN\n",
                                "https://x.example/t/TOKEN/"])
def test_token_from_qr(qr):
    assert ticket_token.token_from_qr(qr) == "TOKEN"
