import pytest

from peaje.common.tariff import Tariff, amount_cents, elapsed_minutes, format_cents, format_duration

TARIFF = Tariff(free_minutes=15, fraction_minutes=60, fraction_cents=2000, daily_max_cents=20000)


@pytest.mark.parametrize(
    ("minutes", "cents"),
    [
        (0, 0),
        (15, 0),  # still free
        (16, 2000),  # first started hour, counted from minute 0
        (60, 2000),
        (61, 4000),
        (130, 6000),
        (600, 20000),  # 10 h hits the daily cap
        (1440, 20000),  # exactly one day
        (1441, 22000),  # one day + one started hour
        (2 * 1440 + 30, 42000),
    ],
)
def test_amount(minutes, cents):
    assert amount_cents(TARIFF, minutes) == cents


def test_without_daily_cap():
    assert amount_cents(Tariff(0, 60, 2000, 0), 600) == 20000
    assert amount_cents(Tariff(0, 60, 2000, 0), 601) == 22000


def test_fractions_of_15_minutes():
    assert amount_cents(Tariff(0, 15, 500, 0), 31) == 1500


def test_elapsed_minutes_rounds_up_and_never_negative():
    assert elapsed_minutes(1000, 1000) == 0
    assert elapsed_minutes(1000, 1001) == 1
    assert elapsed_minutes(1000, 1060) == 1
    assert elapsed_minutes(1000, 900) == 0


def test_format():
    assert format_cents(123450) == "$1,234.50"
    assert format_duration(45) == "45 min"
    assert format_duration(125) == "2 h 05 min"
