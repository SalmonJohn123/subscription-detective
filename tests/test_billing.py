from datetime import date
from decimal import Decimal

import pytest

from app.core.billing import (
    add_months,
    annual_cost,
    due_dates_between,
    monthly_cost,
    nth_due_date,
    roll_forward,
    to_money,
)


@pytest.mark.parametrize(
    "cost, cycle, monthly, annual",
    [
        ("12.00", "monthly", "12.00", "144.00"),
        ("120.00", "yearly", "10.00", "120.00"),
        ("30.00", "quarterly", "10.00", "120.00"),
        ("10.00", "weekly", "43.33", "520.00"),
    ],
)
def test_costs_per_cycle(cost, cycle, monthly, annual):
    assert to_money(monthly_cost(Decimal(cost), cycle)) == Decimal(monthly)
    assert to_money(annual_cost(Decimal(cost), cycle)) == Decimal(annual)


def test_to_money_rounds_half_up():
    assert to_money(Decimal("10.005")) == Decimal("10.01")
    assert to_money(Decimal("10.004")) == Decimal("10.00")


def test_add_months_clamps_to_end_of_month():
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)     # leap year
    assert add_months(date(2026, 11, 15), 3) == date(2027, 2, 15)    # crosses a year


def test_nth_due_date_does_not_drift():
    # Jan 31 -> Feb 28 -> Mar 31, not Mar 28
    assert nth_due_date(date(2026, 1, 31), "monthly", 2) == date(2026, 3, 31)
    assert nth_due_date(date(2026, 12, 1), "weekly", 2) == date(2026, 12, 15)
    assert nth_due_date(date(2026, 12, 1), "yearly", 1) == date(2027, 12, 1)


def test_roll_forward_moves_past_dates():
    new_due, passed = roll_forward(date(2026, 10, 15), "monthly", today=date(2026, 12, 1))
    assert new_due == date(2026, 12, 15)
    assert passed == [date(2026, 10, 15), date(2026, 11, 15)]


def test_roll_forward_leaves_future_dates_alone():
    assert roll_forward(date(2026, 12, 20), "monthly", today=date(2026, 12, 1)) == (date(2026, 12, 20), [])
    # due today counts as not yet passed
    assert roll_forward(date(2026, 12, 1), "monthly", today=date(2026, 12, 1)) == (date(2026, 12, 1), [])


def test_due_dates_between_weekly():
    dates = due_dates_between(date(2026, 12, 1), "weekly", date(2026, 12, 1), date(2026, 12, 21))
    assert dates == [date(2026, 12, 1), date(2026, 12, 8), date(2026, 12, 15)]


def test_due_dates_between_skips_dates_before_start():
    dates = due_dates_between(date(2026, 11, 29), "monthly", date(2026, 12, 1), date(2027, 1, 31))
    assert dates == [date(2026, 12, 29), date(2027, 1, 29)]
