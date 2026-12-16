"""Tickets issued and exits used, in DynamoDB (AWS demo) or SQLite (local network)."""

import time
from contextlib import closing

from peaje.common import config, db

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id    TEXT PRIMARY KEY,
    entered_at   INTEGER NOT NULL,
    station_id   TEXT NOT NULL,
    used_at      INTEGER,
    exit_station TEXT
);
"""


class DynamoStore:
    """Items ``ticket#{id}`` with TTL ``expiresAt``."""

    def __init__(self, table_name: str):
        """Use the given table."""
        self.table = db.dynamodb_table(table_name)

    def create_ticket(self, ticket_id: str, entered_at: int, station_id: str) -> None:
        """Record an issued ticket."""
        self.table.put_item(Item={
            "pk": f"ticket#{ticket_id}", "ticketId": ticket_id, "enteredAt": entered_at, "stationId": station_id,
            "expiresAt": entered_at + config.ticket_ttl_days() * 86400,
        })

    def get_ticket(self, ticket_id: str) -> dict | None:
        """Return a ticket, or None."""
        item = self.table.get_item(Key={"pk": f"ticket#{ticket_id}"}, ConsistentRead=True).get("Item")
        return db.plain(item) if item else None

    def mark_used(self, ticket_id: str, entered_at: int, used_at: int, exit_station: str) -> bool:
        """Mark the exit of a ticket. False when it was already used (each ticket opens the barrier once)."""
        try:
            self.table.update_item(
                Key={"pk": f"ticket#{ticket_id}"},
                UpdateExpression="SET ticketId = :id, enteredAt = if_not_exists(enteredAt, :entered), "
                "usedAt = :used, exitStation = :station, expiresAt = if_not_exists(expiresAt, :expires)",
                ConditionExpression="attribute_not_exists(usedAt)",
                ExpressionAttributeValues={
                    ":id": ticket_id, ":entered": entered_at, ":used": used_at, ":station": exit_station,
                    ":expires": entered_at + config.ticket_ttl_days() * 86400,
                },
            )
            return True
        except Exception as error:
            if db.is_conditional_failure(error):
                return False
            raise


class SqliteStore:
    """One SQLite file on the local server."""

    def __init__(self, path: str):
        """Use the given file."""
        self.path = path
        with closing(self._connect()):
            pass

    def _connect(self):
        return db.sqlite_connect(self.path, SCHEMA)

    def create_ticket(self, ticket_id: str, entered_at: int, station_id: str) -> None:
        """Record an issued ticket."""
        with closing(self._connect()) as connection:
            connection.execute("INSERT INTO tickets (ticket_id, entered_at, station_id) VALUES (?, ?, ?)",
                               (ticket_id, entered_at, station_id))

    def get_ticket(self, ticket_id: str) -> dict | None:
        """Return a ticket, or None."""
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        if not row:
            return None
        return {"ticketId": row["ticket_id"], "enteredAt": row["entered_at"], "stationId": row["station_id"],
                **({"usedAt": row["used_at"], "exitStation": row["exit_station"]} if row["used_at"] else {})}

    def mark_used(self, ticket_id: str, entered_at: int, used_at: int, exit_station: str) -> bool:
        """Mark the exit of a ticket. False when it was already used."""
        with closing(self._connect()) as connection:
            cursor = connection.execute(
                "INSERT INTO tickets (ticket_id, entered_at, station_id, used_at, exit_station) "
                "VALUES (?, ?, '', ?, ?) "
                "ON CONFLICT (ticket_id) DO UPDATE "
                "SET used_at = excluded.used_at, exit_station = excluded.exit_station "
                "WHERE tickets.used_at IS NULL",
                (ticket_id, entered_at, used_at, exit_station),
            )
            return cursor.rowcount == 1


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


def now() -> int:
    """Return the current epoch seconds."""
    return int(time.time())
