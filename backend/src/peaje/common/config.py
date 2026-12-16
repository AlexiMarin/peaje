"""Configuration shared by core and pagos, read from environment variables on every access so tests can change it.

Secrets come from the environment in the local deployment (``NAME``) or from SSM Parameter Store in AWS
(``NAME_PARAMETER`` holds the parameter name). boto3 is only imported in AWS, so the local images do not need it.
"""

import os
import time

from peaje.common.tariff import Tariff

SECRET_CACHE_SECONDS = 300
_secret_cache: dict[str, tuple[float, str]] = {}
_ssm = None


def secret(name: str) -> str:
    """Return a secret: the env var ``name``, or the SSM SecureString named by ``name_PARAMETER``."""
    direct = os.environ.get(name, "")
    if direct:
        return direct
    parameter = os.environ.get(f"{name}_PARAMETER", "")
    if not parameter:
        raise RuntimeError(f"Secret {name} is not configured (set {name} or {name}_PARAMETER).")
    cached = _secret_cache.get(parameter)
    if cached and time.monotonic() - cached[0] < SECRET_CACHE_SECONDS:
        return cached[1]
    global _ssm
    if _ssm is None:
        import boto3

        _ssm = boto3.client("ssm")
    value = _ssm.get_parameter(Name=parameter, WithDecryption=True)["Parameter"]["Value"]
    _secret_cache[parameter] = (time.monotonic(), value)
    return value


def reset() -> None:
    """Forget cached secrets and clients (tests)."""
    global _ssm
    _secret_cache.clear()
    _ssm = None


def store_kind() -> str:
    """Return where data lives: ``dynamodb`` (AWS) or ``sqlite`` (local network)."""
    return os.environ.get("STORE", "dynamodb").lower()


def table_name() -> str:
    """Return the DynamoDB table of this service."""
    return os.environ.get("TABLE_NAME", "")


def sqlite_path() -> str:
    """Return the SQLite file of this service."""
    return os.environ.get("SQLITE_PATH", "/data/peaje.db")


def ticket_signing_key() -> bytes:
    """Return the key that signs tickets. Core signs with it and pagos verifies with it."""
    return secret("TICKET_SIGNING_KEY").encode("utf-8")


def timezone() -> str:
    """Return the IANA time zone used to show times."""
    return os.environ.get("TIMEZONE", "America/Tijuana")


def exit_grace_minutes() -> int:
    """Return the minutes a paid ticket has to leave."""
    return int(os.environ.get("EXIT_GRACE_MINUTES", "15"))


def ticket_ttl_days() -> int:
    """Return how many days ticket data is kept."""
    return int(os.environ.get("TICKET_TTL_DAYS", "90"))


def charge_divisor() -> int:
    """Return how many times smaller the real charge is than the fee: 1 normally, 1000 charges $0.02 for $20.00."""
    return max(1, int(os.environ.get("CHARGE_DIVISOR", "1")))


def tariff() -> Tariff:
    """Return the fee schedule, in cents."""
    return Tariff(
        free_minutes=int(os.environ.get("TARIFF_FREE_MINUTES", "15")),
        fraction_minutes=int(os.environ.get("TARIFF_FRACTION_MINUTES", "60")),
        fraction_cents=int(os.environ.get("TARIFF_FRACTION_CENTS", "2000")),
        daily_max_cents=int(os.environ.get("TARIFF_DAILY_MAX_CENTS", "20000")),
    )
