"""Signed tickets. The QR carries the ticket id and the entry time, signed with HMAC-SHA256.

Whoever holds the key (core signs, pagos verifies) can trust the entry time without a shared database, so the
payment side never needs to reach the parking lot's local network. Nobody can forge a ticket or move its entry
time without the key.

Token = base64url( version (1) | ticket id (12) | entered at, epoch seconds uint32 (4) | HMAC truncated (16) ),
44 characters, short enough for a small QR.
"""

import base64
import hashlib
import hmac
import os
import re
import struct
from dataclasses import dataclass

VERSION = 1
ID_BYTES = 12
MAC_BYTES = 16
DOMAIN = b"peaje-ticket"
_LAYOUT = struct.Struct(f">B{ID_BYTES}sI")
TOKEN_BYTES = _LAYOUT.size + MAC_BYTES
TICKET_ID = re.compile(rf"^[0-9a-f]{{{ID_BYTES * 2}}}$")


@dataclass(frozen=True)
class Ticket:
    """A verified ticket."""

    ticket_id: str
    entered_at: int
    token: str


def _mac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, DOMAIN + data, hashlib.sha256).digest()[:MAC_BYTES]


def issue(key: bytes, entered_at: int, raw_id: bytes | None = None) -> Ticket:
    """Create a signed ticket with a random id."""
    raw_id = os.urandom(ID_BYTES) if raw_id is None else raw_id
    data = _LAYOUT.pack(VERSION, raw_id, entered_at)
    token = base64.urlsafe_b64encode(data + _mac(key, data)).decode().rstrip("=")
    return Ticket(raw_id.hex(), entered_at, token)


def verify(key: bytes, token: str) -> Ticket | None:
    """Return the ticket of a valid token, or None when it is malformed or the signature does not match."""
    if not token or len(token) > 64:
        return None
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    except ValueError:
        return None
    if len(raw) != TOKEN_BYTES:
        return None
    data, mac = raw[:_LAYOUT.size], raw[_LAYOUT.size:]
    if not hmac.compare_digest(mac, _mac(key, data)):
        return None
    version, raw_id, entered_at = _LAYOUT.unpack(data)
    if version != VERSION:
        return None
    return Ticket(raw_id.hex(), entered_at, token)


def token_from_qr(qr: str) -> str:
    """Return the token of a scanned QR: the full URL (.../t/<token>?...) or the bare token."""
    value = qr.strip().split("?", 1)[0].split("#", 1)[0].rstrip("/")
    return value.rsplit("/t/", 1)[-1] if "/t/" in value else value


def is_ticket_id(value: str) -> bool:
    """Tell whether a value has the shape of a ticket id (24 lowercase hex characters)."""
    return bool(TICKET_ID.match(value))
