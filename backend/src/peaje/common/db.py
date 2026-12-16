"""Small helpers for the two storage backends: DynamoDB (AWS) and SQLite (local network)."""

import os
import sqlite3


def dynamodb_table(name: str):
    """Return a DynamoDB table resource (boto3 imported only here)."""
    import boto3

    return boto3.resource("dynamodb").Table(name)


def is_conditional_failure(error: Exception) -> bool:
    """Tell whether a botocore ClientError is a failed ConditionExpression."""
    response = getattr(error, "response", None) or {}
    return response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


def sqlite_connect(path: str, schema: str) -> sqlite3.Connection:
    """Open SQLite in autocommit mode with WAL, creating the schema. One connection per call keeps threads safe."""
    if path != ":memory:":
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    connection = sqlite3.connect(path, isolation_level=None, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA busy_timeout=10000")
    connection.executescript(schema)
    return connection


def plain(item: dict) -> dict:
    """Turn DynamoDB Decimals into ints (every number stored here is an integer)."""
    return {key: int(value) if type(value).__name__ == "Decimal" else value for key, value in item.items()}
