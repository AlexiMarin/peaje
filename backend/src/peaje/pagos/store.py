"""Payment state per ticket and applied pey webhooks, in DynamoDB (AWS) or SQLite (local).

A payment record is created the first time someone presses "Pagar"; until then the ticket only exists in its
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
    link_id            TEXT,
    link_url           TEXT,
    link_amount_cents  INTEGER,
    link_created_at    INTEGER,
    paid_at            INTEGER,
    paid_link_id       TEXT,
    paid_amount_cents  INTEGER
);
CREATE TABLE IF NOT EXISTS payment_links (
    link_id    TEXT PRIMARY KEY,
    ticket_id  TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS transactions (
    transaction_id TEXT PRIMARY KEY,
    ticket_id      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS webhooks (
    webhook_id  TEXT PRIMARY KEY,
    type        TEXT,
    received_at INTEGER NOT NULL
);
"""


class DynamoStore:
    """Items ``payment#{ticketId}`` and ``webhook#{webhookId}``, TTL ``expiresAt``."""

    def __init__(self, table_name: str):
        """Use the given table."""
        self.table = db.dynamodb_table(table_name)

    def get(self, ticket_id: str) -> dict | None:
        """Return the payment record of a ticket, or None."""
        item = self.table.get_item(Key={"pk": f"payment#{ticket_id}"}, ConsistentRead=True).get("Item")
        return db.plain(item) if item else None

    def save_link(self, ticket_id: str, entered_at: int, link_id: str, link_url: str, amount_cents: int,
                  created_at: int) -> bool:
        """Remember the latest payment link of a pending ticket. False when the ticket is already paid."""
        try:
            self.table.update_item(
                Key={"pk": f"payment#{ticket_id}"},
                UpdateExpression="SET ticketId = :ticket, enteredAt = :entered, "
                "#status = if_not_exists(#status, :pending), "
                "linkId = :id, linkUrl = :url, linkAmountCents = :amount, linkCreatedAt = :at, expiresAt = :expires "
                "ADD paymentLinkIds :ids",
                ConditionExpression="attribute_not_exists(pk) OR #status = :pending",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":ticket": ticket_id, ":entered": entered_at, ":pending": PENDING, ":id": link_id,
                    ":url": link_url, ":amount": amount_cents, ":at": created_at, ":ids": {link_id},
                    ":expires": entered_at + config.ticket_ttl_days() * 86400,
                },
            )
            return True
        except Exception as error:
            if db.is_conditional_failure(error):
                return False
            raise

    def mark_paid(self, ticket_id: str, link_id: str, amount_cents: int, transaction_ids: set[str],
                  paid_at: int) -> str:
        """Mark a ticket as paid. Idempotent."""
        key = {"pk": f"payment#{ticket_id}"}
        try:
            self.table.update_item(
                Key=key,
                UpdateExpression="SET #status = :paid, paidAt = :at, paidLinkId = :link, paidAmountCents = :amount "
                "ADD transactionIds :txs",
                ConditionExpression="attribute_exists(pk) AND #status = :pending",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={":paid": PAID, ":pending": PENDING, ":at": paid_at, ":link": link_id,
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
            links = {r[0] for r in connection.execute("SELECT link_id FROM payment_links WHERE ticket_id = ?",
                                                      (ticket_id,))}
            txs = {r[0] for r in connection.execute("SELECT transaction_id FROM transactions WHERE ticket_id = ?",
                                                    (ticket_id,))}
        record = {
            "ticketId": row["ticket_id"], "enteredAt": row["entered_at"], "status": row["status"],
            "linkId": row["link_id"], "linkUrl": row["link_url"], "linkAmountCents": row["link_amount_cents"],
            "linkCreatedAt": row["link_created_at"], "paidAt": row["paid_at"], "paidLinkId": row["paid_link_id"],
            "paidAmountCents": row["paid_amount_cents"], "paymentLinkIds": links, "transactionIds": txs,
        }
        return {key: value for key, value in record.items() if value not in (None, set())}

    def save_link(self, ticket_id: str, entered_at: int, link_id: str, link_url: str, amount_cents: int,
                  created_at: int) -> bool:
        """Remember the latest payment link of a pending ticket. False when the ticket is already paid."""
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = connection.execute(
                    "INSERT INTO payments (ticket_id, entered_at, status, link_id, link_url, link_amount_cents, "
                    "link_created_at) VALUES (?, ?, 'pending', ?, ?, ?, ?) "
                    "ON CONFLICT (ticket_id) DO UPDATE SET link_id = excluded.link_id, link_url = excluded.link_url, "
                    "link_amount_cents = excluded.link_amount_cents, link_created_at = excluded.link_created_at "
                    "WHERE payments.status = 'pending'",
                    (ticket_id, entered_at, link_id, link_url, amount_cents, created_at),
                )
                if cursor.rowcount != 1:
                    connection.execute("ROLLBACK")
                    return False
                connection.execute("INSERT OR IGNORE INTO payment_links VALUES (?, ?, ?, ?)",
                                   (link_id, ticket_id, amount_cents, created_at))
                connection.execute("COMMIT")
                return True
            except Exception:
                connection.execute("ROLLBACK")
                raise

    def mark_paid(self, ticket_id: str, link_id: str, amount_cents: int, transaction_ids: set[str],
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
                        "UPDATE payments SET status = 'paid', paid_at = ?, paid_link_id = ?, paid_amount_cents = ? "
                        "WHERE ticket_id = ?", (paid_at, link_id, amount_cents, ticket_id))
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
