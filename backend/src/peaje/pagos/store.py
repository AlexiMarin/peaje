"""Payment state per ticket and applied pey webhooks, in DynamoDB (AWS) or SQLite (local).

A payment record is created with the first CoDi request sent for a ticket; until then the ticket only exists in its
signed QR. ``mark_paid`` answers one of: ``paid`` (applied now), ``already_paid`` (same payment seen again),
``extra_payment`` (already paid and these are new transactions: paid twice, refund it) or ``unknown_ticket``.
"""

import time
from contextlib import closing

from peaje.common import config, db

PENDING = "pending"
PAID = "paid"
WEBHOOK_TTL_SECONDS = 7 * 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS payments (
    ticket_id          TEXT PRIMARY KEY,
    entered_at         INTEGER NOT NULL,
    status             TEXT NOT NULL,
    request_id         TEXT,
    request_amount_cents INTEGER,
    request_phone_hash TEXT,
    requested_at       INTEGER,
    paid_at            INTEGER,
    paid_request_id    TEXT,
    paid_amount_cents  INTEGER
);
CREATE TABLE IF NOT EXISTS payment_requests (
    request_id TEXT PRIMARY KEY,
    ticket_id  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS qr_images (
    request_id TEXT PRIMARY KEY,
    image      TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS phone_requests (
    phone_hash TEXT NOT NULL,
    time_window INTEGER NOT NULL,
    total      INTEGER NOT NULL,
    PRIMARY KEY (phone_hash, time_window)
);
CREATE TABLE IF NOT EXISTS transactions (
    transaction_id TEXT PRIMARY KEY,
    ticket_id      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS demo_tickets (
    ticket_id TEXT PRIMARY KEY,
    minutes   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS webhooks (
    webhook_id  TEXT PRIMARY KEY,
    type        TEXT,
    received_at INTEGER NOT NULL
);
"""


class DynamoStore:
    """Items ``payment#``, ``request#``, ``qr#``, ``phone#``, ``webhook#`` and ``demo#`` + id, TTL ``expiresAt``."""

    def __init__(self, table_name: str):
        """Use the given table."""
        self.table = db.dynamodb_table(table_name)

    def get(self, ticket_id: str) -> dict | None:
        """Return the payment record of a ticket, or None."""
        item = self.table.get_item(Key={"pk": f"payment#{ticket_id}"}, ConsistentRead=True).get("Item")
        return db.plain(item) if item else None

    def save_request(self, ticket_id: str, entered_at: int, request_id: str, amount_cents: int, phone_hash: str,
                     requested_at: int) -> None:
        """Remember the latest CoDi request of a ticket (unless it was paid meanwhile) and whose request it is."""
        expires = entered_at + config.ticket_ttl_days() * 86400
        self.table.put_item(Item={"pk": f"request#{request_id}", "ticketId": ticket_id, "expiresAt": expires})
        try:
            self.table.update_item(
                Key={"pk": f"payment#{ticket_id}"},
                UpdateExpression="SET ticketId = :ticket, enteredAt = :entered, "
                "#status = if_not_exists(#status, :pending), requestId = :id, requestAmountCents = :amount, "
                "requestPhoneHash = :phone, requestedAt = :at, expiresAt = :expires",
                ConditionExpression="attribute_not_exists(pk) OR #status = :pending",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":ticket": ticket_id, ":entered": entered_at, ":pending": PENDING, ":id": request_id,
                    ":amount": amount_cents, ":phone": phone_hash, ":at": requested_at, ":expires": expires,
                },
            )
        except Exception as error:
            if not db.is_conditional_failure(error):
                raise

    def ticket_of_request(self, request_id: str) -> str | None:
        """Return the ticket a CoDi request was sent for, or None."""
        item = self.table.get_item(Key={"pk": f"request#{request_id}"}, ConsistentRead=True).get("Item")
        return item["ticketId"] if item else None

    def save_qr_image(self, request_id: str, image: str, expires_at: int) -> None:
        """Keep the PNG (base64) of a CoDi QR until it expires."""
        self.table.put_item(Item={"pk": f"qr#{request_id}", "image": image, "expiresAt": expires_at})

    def qr_image(self, request_id: str) -> str | None:
        """Return the PNG (base64) of a CoDi QR, or None when the request is not a QR."""
        item = self.table.get_item(Key={"pk": f"qr#{request_id}"}, ConsistentRead=True).get("Item")
        return item["image"] if item else None

    def count_phone_request(self, phone_hash: str, window: int, window_seconds: int) -> int:
        """Count one more request to a phone in a time window and return the total."""
        answer = self.table.update_item(
            Key={"pk": f"phone#{phone_hash}#{window}"},
            UpdateExpression="SET expiresAt = :expires ADD requestCount :one",
            ExpressionAttributeValues={":one": 1, ":expires": (window + 1) * window_seconds},
            ReturnValues="UPDATED_NEW",
        )
        return int(answer["Attributes"]["requestCount"])

    def mark_paid(self, ticket_id: str, request_id: str, amount_cents: int, transaction_ids: set[str],
                  paid_at: int) -> str:
        """Mark a ticket as paid. Idempotent."""
        key = {"pk": f"payment#{ticket_id}"}
        try:
            self.table.update_item(
                Key=key,
                UpdateExpression="SET #status = :paid, paidAt = :at, paidRequestId = :request, "
                "paidAmountCents = :amount ADD transactionIds :txs",
                ConditionExpression="attribute_exists(pk) AND #status = :pending",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={":paid": PAID, ":pending": PENDING, ":at": paid_at, ":request": request_id,
                                           ":amount": amount_cents, ":txs": transaction_ids},
            )
            return PAID
        except Exception as error:
            if not db.is_conditional_failure(error):
                raise
        try:
            answer = self.table.update_item(
                Key=key, UpdateExpression="ADD transactionIds :txs", ConditionExpression="attribute_exists(pk)",
                ExpressionAttributeValues={":txs": transaction_ids}, ReturnValues="ALL_OLD",
            )
        except Exception as error:
            if db.is_conditional_failure(error):
                return "unknown_ticket"
            raise
        known = set(answer.get("Attributes", {}).get("transactionIds", set()))
        return "extra_payment" if transaction_ids - known else "already_paid"

    def webhook_seen(self, webhook_id: str) -> bool:
        """Tell whether a pey webhook was already applied."""
        return "Item" in self.table.get_item(Key={"pk": f"webhook#{webhook_id}"}, ConsistentRead=True)

    def mark_webhook_seen(self, webhook_id: str, event_type: str) -> None:
        """Remember an applied pey webhook for a week."""
        now = int(time.time())
        self.table.put_item(Item={"pk": f"webhook#{webhook_id}", "type": event_type, "receivedAt": now,
                                  "expiresAt": now + WEBHOOK_TTL_SECONDS})

    def demo_minutes(self, ticket_id: str) -> int | None:
        """Return the simulated minutes of a demo ticket, or None when it is not one."""
        item = self.table.get_item(Key={"pk": f"demo#{ticket_id}"}, ConsistentRead=True).get("Item")
        return int(item["minutes"]) if item else None

    def save_demo_minutes(self, ticket_id: str, minutes: int) -> None:
        """Set the simulated minutes of a demo ticket."""
        self.table.put_item(Item={"pk": f"demo#{ticket_id}", "minutes": minutes,
                                  "expiresAt": int(time.time()) + config.ticket_ttl_days() * 86400})


class SqliteStore:
    """One SQLite file next to the pagos container."""

    def __init__(self, path: str):
        """Use the given file."""
        self.path = path
        with closing(self._connect()):
            pass

    def _connect(self):
        return db.sqlite_connect(self.path, SCHEMA)

    def get(self, ticket_id: str) -> dict | None:
        """Return the payment record of a ticket, or None."""
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM payments WHERE ticket_id = ?", (ticket_id,)).fetchone()
            if not row:
                return None
            txs = {r[0] for r in connection.execute("SELECT transaction_id FROM transactions WHERE ticket_id = ?",
                                                    (ticket_id,))}
        record = {
            "ticketId": row["ticket_id"], "enteredAt": row["entered_at"], "status": row["status"],
            "requestId": row["request_id"], "requestAmountCents": row["request_amount_cents"],
            "requestPhoneHash": row["request_phone_hash"], "requestedAt": row["requested_at"], "paidAt": row["paid_at"],
            "paidRequestId": row["paid_request_id"], "paidAmountCents": row["paid_amount_cents"],
            "transactionIds": txs,
        }
        return {key: value for key, value in record.items() if value not in (None, set())}

    def save_request(self, ticket_id: str, entered_at: int, request_id: str, amount_cents: int, phone_hash: str,
                     requested_at: int) -> None:
        """Remember the latest CoDi request of a ticket (unless it was paid meanwhile) and whose request it is."""
        with closing(self._connect()) as connection:
            connection.execute("INSERT OR IGNORE INTO payment_requests VALUES (?, ?)", (request_id, ticket_id))
            connection.execute(
                "INSERT INTO payments (ticket_id, entered_at, status, request_id, request_amount_cents, "
                "request_phone_hash, requested_at) VALUES (?, ?, 'pending', ?, ?, ?, ?) "
                "ON CONFLICT (ticket_id) DO UPDATE SET request_id = excluded.request_id, "
                "request_amount_cents = excluded.request_amount_cents, "
                "request_phone_hash = excluded.request_phone_hash, requested_at = excluded.requested_at "
                "WHERE payments.status = 'pending'",
                (ticket_id, entered_at, request_id, amount_cents, phone_hash, requested_at),
            )

    def ticket_of_request(self, request_id: str) -> str | None:
        """Return the ticket a CoDi request was sent for, or None."""
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT ticket_id FROM payment_requests WHERE request_id = ?",
                                     (request_id,)).fetchone()
        return row["ticket_id"] if row else None

    def save_qr_image(self, request_id: str, image: str, expires_at: int) -> None:
        """Keep the PNG (base64) of a CoDi QR until it expires."""
        with closing(self._connect()) as connection:
            connection.execute("DELETE FROM qr_images WHERE expires_at < ?", (int(time.time()),))
            connection.execute("INSERT OR REPLACE INTO qr_images VALUES (?, ?, ?)", (request_id, image, expires_at))

    def qr_image(self, request_id: str) -> str | None:
        """Return the PNG (base64) of a CoDi QR, or None when the request is not a QR."""
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT image FROM qr_images WHERE request_id = ?", (request_id,)).fetchone()
        return row["image"] if row else None

    def count_phone_request(self, phone_hash: str, window: int, window_seconds: int) -> int:
        """Count one more request to a phone in a time window and return the total."""
        with closing(self._connect()) as connection:
            connection.execute("DELETE FROM phone_requests WHERE time_window < ?", (window,))
            return connection.execute(
                "INSERT INTO phone_requests VALUES (?, ?, 1) "
                "ON CONFLICT (phone_hash, time_window) DO UPDATE SET total = total + 1 RETURNING total",
                (phone_hash, window)).fetchone()["total"]

    def mark_paid(self, ticket_id: str, request_id: str, amount_cents: int, transaction_ids: set[str],
                  paid_at: int) -> str:
        """Mark a ticket as paid. Idempotent."""
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute("SELECT status FROM payments WHERE ticket_id = ?", (ticket_id,)).fetchone()
                if not row:
                    connection.execute("ROLLBACK")
                    return "unknown_ticket"
                new = 0
                for transaction_id in sorted(transaction_ids):
                    new += connection.execute("INSERT OR IGNORE INTO transactions VALUES (?, ?)",
                                              (transaction_id, ticket_id)).rowcount
                if row["status"] == PENDING:
                    connection.execute(
                        "UPDATE payments SET status = 'paid', paid_at = ?, paid_request_id = ?, paid_amount_cents = ? "
                        "WHERE ticket_id = ?", (paid_at, request_id, amount_cents, ticket_id))
                    result = PAID
                else:
                    result = "extra_payment" if new else "already_paid"
                connection.execute("COMMIT")
                return result
            except Exception:
                connection.execute("ROLLBACK")
                raise

    def webhook_seen(self, webhook_id: str) -> bool:
        """Tell whether a pey webhook was already applied."""
        with closing(self._connect()) as connection:
            return connection.execute("SELECT 1 FROM webhooks WHERE webhook_id = ?", (webhook_id,)).fetchone() \
                is not None

    def mark_webhook_seen(self, webhook_id: str, event_type: str) -> None:
        """Remember an applied pey webhook."""
        with closing(self._connect()) as connection:
            connection.execute("INSERT OR IGNORE INTO webhooks VALUES (?, ?, ?)",
                               (webhook_id, event_type, int(time.time())))

    def demo_minutes(self, ticket_id: str) -> int | None:
        """Return the simulated minutes of a demo ticket, or None when it is not one."""
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT minutes FROM demo_tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        return row["minutes"] if row else None

    def save_demo_minutes(self, ticket_id: str, minutes: int) -> None:
        """Set the simulated minutes of a demo ticket."""
        with closing(self._connect()) as connection:
            connection.execute("INSERT OR REPLACE INTO demo_tickets VALUES (?, ?)", (ticket_id, minutes))


_store = None


def get():
    """Return the configured store."""
    global _store
    if _store is None:
        _store = SqliteStore(config.sqlite_path()) if config.store_kind() == "sqlite" \
            else DynamoStore(config.table_name())
    return _store


def reset() -> None:
    """Forget the store (tests)."""
    global _store
    _store = None
