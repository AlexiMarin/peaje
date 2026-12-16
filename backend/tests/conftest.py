import base64
import hashlib
import hmac
import json
import os
import time
from urllib.parse import urlsplit

import boto3
import pytest
from moto import mock_aws

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

from peaje.common import config
from peaje.common.localserver import build_event
from peaje.core import handler as core
from peaje.core import pagos_client
from peaje.core import store as core_store
from peaje.pagos import handler as pagos
from peaje.pagos import pey
from peaje.pagos import store as pagos_store

PEY_API_KEY = "sk_live_test"
STATION_KEY = "station-secret"
INTERNAL_KEY = "internal-secret"
SIGNING_KEY = "signing-secret"
WEBHOOK_SECRET = "whsec_" + base64.b64encode(b"0123456789abcdef0123456789abcdef").decode()
PAGOS_URL = "https://pago.peaje.example"


class FakePey:
    """In-memory stand-in for the pey API, plugged into peaje.pagos.pey.sender."""

    def __init__(self):
        self.calls = []
        self.fail_next = None
        self.counter = 0
        self.transactions = {}

    def __call__(self, method, url, headers, body, timeout):
        path = urlsplit(url).path
        self.calls.append((method, path, json.loads(body) if body else None))
        if self.fail_next:
            status, self.fail_next = self.fail_next, None
            return status, json.dumps({"error": {"type": "PEY_ERROR", "message": "boom"}}).encode()
        if headers.get("Authorization") != f"Bearer {PEY_API_KEY}":
            return 401, json.dumps({"error": {"type": "AUTH_ERROR", "message": "Unauthorized"}}).encode()
        if method == "POST" and path == "/codi/pn":
            self.counter += 1
            return 200, json.dumps({"transactionId": f"01PN{self.counter:08d}", "codiId": "1" * 20}).encode()
        if method == "POST" and path == "/codi/qr":
            self.counter += 1
            return 201, json.dumps({"id": f"qr{self.counter:08d}", "qrString": "{}", "qrImage": "aW1n"}).encode()
        if method == "GET" and path.startswith("/transaction/codi/qr/"):
            return 200, json.dumps({"items": self.transactions.get(path.rsplit("/", 1)[1], [])}).encode()
        if method == "GET" and path.startswith("/transaction/"):
            transaction_id = path.rsplit("/", 1)[1]
            return 200, json.dumps(self.transactions.get(transaction_id, {"status": "PENDING"})).encode()
        return 404, b"{}"

    def qrs(self):
        return [payload for _, path, payload in self.calls if path == "/codi/qr"]

    def requests(self):
        return [payload for _, path, payload in self.calls if path == "/codi/pn"]


def _reset():
    config.reset()
    core_store.reset()
    pagos_store.reset()


@pytest.fixture(params=["dynamodb", "sqlite"])
def env(request, monkeypatch, tmp_path):
    """Both services configured, once with DynamoDB + SSM (AWS) and once with SQLite + env secrets (local)."""
    monkeypatch.setenv("PAGOS_PUBLIC_URL", PAGOS_URL)
    monkeypatch.setenv("PUBLIC_BASE_URL", PAGOS_URL)
    secrets = {"STATION_KEY": STATION_KEY, "INTERNAL_API_KEY": INTERNAL_KEY, "TICKET_SIGNING_KEY": SIGNING_KEY,
               "PEY_API_KEY": PEY_API_KEY, "PEY_WEBHOOK_SECRET": WEBHOOK_SECRET}
    if request.param == "sqlite":
        monkeypatch.setenv("STORE", "sqlite")
        monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "peaje.db"))
        for name, value in secrets.items():
            monkeypatch.setenv(name, value)
        _reset()
        yield request.param
        _reset()
        return

    monkeypatch.setenv("STORE", "dynamodb")
    monkeypatch.setenv("TABLE_NAME", "peaje-test")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="peaje-test",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        ssm = boto3.client("ssm")
        for name, value in secrets.items():
            ssm.put_parameter(Name=f"/peaje/test/{name}", Value=value, Type="SecureString")
            monkeypatch.setenv(f"{name}_PARAMETER", f"/peaje/test/{name}")
        _reset()
        yield request.param
        _reset()


@pytest.fixture
def fake_pey(monkeypatch):
    fake = FakePey()
    monkeypatch.setattr(pey, "sender", fake)
    return fake


@pytest.fixture(autouse=True)
def pagos_in_process(monkeypatch):
    """Core reaches pagos through its router, as it would over HTTP."""
    calls = []

    def sender(url, headers):
        parts = urlsplit(url)
        event = build_event(pagos.router, "GET", parts.path, headers, b"", parts.netloc)
        calls.append(parts.path)
        answer = pagos.router(event)
        return answer["statusCode"], answer["body"].encode()

    monkeypatch.setattr(pagos_client, "sender", sender)
    return calls


def request(router, method, target, body=None, headers=None):
    """Send a request through a router the way the local HTTP server does."""
    raw = body.encode() if isinstance(body, str) else json.dumps(body).encode() if body is not None else b""
    event = build_event(router, method, target, headers or {}, raw, "pago.peaje.example")
    assert event is not None, f"no route for {method} {target}"
    answer = router(event)
    if answer.get("headers", {}).get("Content-Type") == "application/json":
        return answer["statusCode"], json.loads(answer["body"])
    return answer["statusCode"], answer


def signed_webhook(payload, webhook_id="msg_1", timestamp=None, secret=WEBHOOK_SECRET):
    body = json.dumps(payload)
    timestamp = str(int(time.time()) if timestamp is None else timestamp)
    key = base64.b64decode(secret.removeprefix("whsec_"))
    signature = base64.b64encode(hmac.new(key, f"{webhook_id}.{timestamp}.{body}".encode(), hashlib.sha256).digest())
    headers = {"webhook-id": webhook_id, "webhook-timestamp": timestamp, "webhook-signature": f"v1,{signature.decode()}"}
    return request(pagos.router, "POST", "/webhooks/pey", body=body, headers=headers)


__all__ = ["core", "pagos", "request", "signed_webhook"]
