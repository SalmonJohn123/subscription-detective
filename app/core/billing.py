"""
Money and billing-cycle rules: what a subscription costs per month / per year,
and when its next payments fall due.

Money is handled with Decimal instead of float, because floats cannot store
most cents exactly (0.1 + 0.2 == 0.30000000000000004).
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

# Supported billing cycles, in the order they are shown to users
CYCLES = ("weekly", "monthly", "quarterly", "yearly")

# How many payments happen in one year for each cycle
PAYMENTS_PER_YEAR = {
    "weekly": Decimal(52),
    "monthly": Decimal(12),
    "quarterly": Decimal(4),
    "yearly": Decimal(1),
}

# How many months one cycle lasts (weekly is handled separately in days)
MONTHS_PER_CYCLE = {"monthly": 1, "quarterly": 3, "yearly": 12}

CENT = Decimal("0.01")


def to_money(value) -> Decimal:
    """Round a number to whole cents, e.g. Decimal("10.005") -> Decimal("10.01")."""
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def annual_cost(cost: Decimal, cycle: str) -> Decimal:
    """Exact cost per year."""
    return Decimal(cost) * PAYMENTS_PER_YEAR[cycle]


def monthly_cost(cost: Decimal, cycle: str) -> Decimal:
    """Exact average cost per month (not rounded: round only when displaying)."""
    return annual_cost(cost, cycle) / 12


# ============================================================
# Dates
# ============================================================
def add_months(start: date, months: int) -> date:
    """Add whole months to a date, keeping the day where possible.
    If the day does not exist in the target month it is clamped:
    2026-01-31 + 1 month -> 2026-02-28."""
    month_index = start.month - 1 + months
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(start.day, last_day))


def nth_due_date(first_due: date, cycle: str, n: int) -> date:
    """The n-th payment date after first_due (n=0 is first_due itself).

    Always counting from the same first date avoids "drift": Jan 31 -> Feb 28
    -> Mar 31 (correct) instead of Jan 31 -> Feb 28 -> Mar 28.
    """
    if cycle == "weekly":
        return first_due + timedelta(weeks=n)
    return add_months(first_due, n * MONTHS_PER_CYCLE[cycle])


def roll_forward(next_due: date, cycle: str, today: date) -> tuple[date, list[date]]:
    """Move a due date that is already in the past to the next date on or after today.

    Returns (new next due date, list of the payment dates that were passed).
    Example: monthly, due 2026-10-15, today 2026-12-01
             -> (2026-12-15, [2026-10-15, 2026-11-15])
    """
    passed = []
    n = 0
    current = next_due
    while current < today:
        passed.append(current)
        n += 1
        current = nth_due_date(next_due, cycle, n)
    return current, passed


def due_dates_between(next_due: date, cycle: str, start: date, end: date) -> list[date]:
    """All payment dates from next_due onwards that fall within [start, end] (inclusive)."""
    dates = []
    n = 0
    current = next_due
    while current <= end:
        if current >= start:
            dates.append(current)
        n += 1
        current = nth_due_date(next_due, cycle, n)
    return dates
