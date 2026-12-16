"""Parking fee by elapsed time. All money is in integer cents of MXN."""

import math
from dataclasses import dataclass

MINUTES_PER_DAY = 24 * 60


@dataclass(frozen=True)
class Tariff:
    """Fee schedule.

    - The first ``free_minutes`` cost nothing (counting from the ticket print).
    - After that, every started block of ``fraction_minutes`` costs ``fraction_cents``, counted from minute 0.
    - Each 24-hour period costs at most ``daily_max_cents`` (0 means no cap).
    """

    free_minutes: int
    fraction_minutes: int
    fraction_cents: int
    daily_max_cents: int


def elapsed_minutes(entered_at: int, now: int) -> int:
    """Return the started minutes between two epoch seconds (never negative)."""
    return max(0, math.ceil((now - entered_at) / 60))


def _period_cents(tariff: Tariff, minutes: int) -> int:
    blocks = math.ceil(minutes / tariff.fraction_minutes)
    cents = blocks * tariff.fraction_cents
    if tariff.daily_max_cents:
        cents = min(cents, tariff.daily_max_cents)
    return cents


def amount_cents(tariff: Tariff, minutes: int) -> int:
    """Return the fee for a stay of ``minutes``."""
    if minutes <= tariff.free_minutes:
        return 0
    full_days, rest = divmod(minutes, MINUTES_PER_DAY)
    return full_days * _period_cents(tariff, MINUTES_PER_DAY) + (_period_cents(tariff, rest) if rest else 0)


def charge_cents(fee_cents: int, divisor: int) -> int:
    """Return what is really charged for a fee. Demos divide it, down to one cent."""
    return max(1, round(fee_cents / divisor)) if fee_cents > 0 else 0


def format_cents(cents: int) -> str:
    """Format cents as "$1,234.50"."""
    return f"${cents / 100:,.2f}"


def format_duration(minutes: int) -> str:
    """Format minutes as "2 h 05 min" or "45 min"."""
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest:02d} min" if hours else f"{rest} min"
