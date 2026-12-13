from datetime import date
from decimal import Decimal

import pytest

from app.core.validation import clean_category, clean_name, parse_cost, parse_cycle, parse_date


@pytest.mark.parametrize("text, expected", [
    ("2026-12-01", date(2026, 12, 1)),
    (" 2028-02-29 ", date(2028, 2, 29)),
    (date(2026, 1, 5), date(2026, 1, 5)),
])
def test_parse_date_valid(text, expected):
    assert parse_date(text) == expected


@pytest.mark.parametrize("text", ["2026-02-31", "2026-13-01", "2026-1-5", "2026-02-29", "12/01/2026", "", None])
def test_parse_date_invalid(text):
    with pytest.raises(ValueError):
        parse_date(text)


@pytest.mark.parametrize("value, expected", [
    ("12.99", Decimal("12.99")),
    ("$1,200", Decimal("1200.00")),
    (5, Decimal("5.00")),
    ("0.99", Decimal("0.99")),
    # A decimal comma, as written in much of the world (and saved by Excel there)
    ("15,49", Decimal("15.49")),
    ("0,99", Decimal("0.99")),
    ("9,5", Decimal("9.50")),
    ("$ 15,49", Decimal("15.49")),
    ("1.299,50", Decimal("1299.50")),
    # A comma grouping thousands stays a thousands separator
    ("1,299", Decimal("1299.00")),
    ("1,299.50", Decimal("1299.50")),
    ("99,999", Decimal("99999.00")),
])
def test_parse_cost_valid(value, expected):
    assert parse_cost(value) == expected


@pytest.mark.parametrize("value", ["0", "-5", "abc", "nan", "inf", "12.999", "1000000", None, True, ""])
def test_parse_cost_invalid(value):
    with pytest.raises(ValueError):
        parse_cost(value)


def test_parse_cycle():
    assert parse_cycle(" Monthly ") == "monthly"
    assert parse_cycle("weekly") == "weekly"
    with pytest.raises(ValueError):
        parse_cycle("daily")


def test_clean_name_and_category():
    assert clean_name("  Netflix   Premium ") == "Netflix Premium"
    assert clean_category(" Music ") == "Music"
    for bad in ["", "   ", None, "x" * 61]:
        with pytest.raises(ValueError):
            clean_name(bad)
