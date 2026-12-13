"""
Spending statistics. Every function takes a list of subscriptions (anything
with name / cost / billing_cycle / category / next_payment) and returns
plain values, so the results can be shown in HTML pages or returned as JSON.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from app.core.billing import add_months, annual_cost, due_dates_between, monthly_cost, to_money
from app.core.types import SubscriptionLike


@dataclass
class Payment:
    """One expected payment: which subscription, on which date, how much."""
    date: date
    subscription: SubscriptionLike

    @property
    def amount(self) -> Decimal:
        return to_money(self.subscription.cost)


@dataclass
class BudgetStatus:
    budget: Decimal
    spent: Decimal
    remaining: Decimal
    percent: int          # spent as a percentage of the budget
    level: str            # "ok" (< 80%), "warning" (80-100%) or "over" (> 100%)


# ============================================================
# Totals
# ============================================================
def total_monthly(subs) -> Decimal:
    """Average monthly spending, rounded to cents."""
    return to_money(sum((monthly_cost(s.cost, s.billing_cycle) for s in subs), Decimal(0)))


def total_annual(subs) -> Decimal:
    """Annual spending, rounded to cents."""
    return to_money(sum((annual_cost(s.cost, s.billing_cycle) for s in subs), Decimal(0)))


def spending_by_category(subs) -> dict[str, Decimal]:
    """{category: average monthly spending}, largest first."""
    totals: dict[str, Decimal] = {}
    for s in subs:
        totals[s.category] = totals.get(s.category, Decimal(0)) + monthly_cost(s.cost, s.billing_cycle)
    ordered = sorted(totals.items(), key=lambda pair: (-pair[1], pair[0].lower()))
    return {category: to_money(amount) for category, amount in ordered}


def savings_if_cancelled(subs, names) -> dict[str, Decimal]:
    """Monthly and annual savings from cancelling the given names (case-insensitive)."""
    wanted = {n.strip().lower() for n in (names or []) if isinstance(n, str)}
    chosen = [s for s in subs if s.name.strip().lower() in wanted]
    return {"monthly": total_monthly(chosen), "annual": total_annual(chosen)}


# ============================================================
# Payments over time
# ============================================================
def payments_between(subs, start: date, end: date) -> list[Payment]:
    """Every expected payment in [start, end], sorted by date, then name.
    A weekly subscription can appear several times."""
    payments = [
        Payment(day, s)
        for s in subs
        for day in due_dates_between(s.next_payment, s.billing_cycle, start, end)
    ]
    payments.sort(key=lambda p: (p.date, p.subscription.name.lower()))
    return payments


def upcoming_payments(subs, today: date, days: int) -> list[Payment]:
    """Payments due from today to today + days (inclusive). Empty if days < 0."""
    if days < 0:
        return []
    return payments_between(subs, today, today + timedelta(days=days))


def calendar_month(subs, year: int, month: int) -> dict[date, list[Payment]]:
    """{day: payments on that day} for one calendar month."""
    first = date(year, month, 1)
    last = date(year, month, calendar.monthrange(year, month)[1])
    by_day: dict[date, list[Payment]] = {}
    for payment in payments_between(subs, first, last):
        by_day.setdefault(payment.date, []).append(payment)
    return by_day


def monthly_cash_flow(subs, start: date, months: int = 12) -> list[tuple[date, Decimal]]:
    """What will actually be charged in each of the next `months` calendar months,
    starting with the month that contains `start`. Unlike total_monthly, a
    yearly plan shows up as one big payment in a single month."""
    first_month = date(start.year, start.month, 1)
    result = []
    for i in range(months):
        month_start = add_months(first_month, i)
        month_end = date(month_start.year, month_start.month,
                         calendar.monthrange(month_start.year, month_start.month)[1])
        # Payments before `start` in the first month have already happened
        window_start = max(month_start, start)
        amount = sum((p.amount for p in payments_between(subs, window_start, month_end)), Decimal(0))
        result.append((month_start, to_money(amount)))
    return result


# ============================================================
# Budget
# ============================================================
def budget_status(subs, budget: Decimal | None) -> BudgetStatus | None:
    """Compare average monthly spending with a monthly budget (None if no budget is set)."""
    if budget is None or budget <= 0:
        return None
    spent = total_monthly(subs)
    percent = int((spent / budget * 100).to_integral_value())
    if percent > 100:
        level = "over"
    elif percent >= 80:
        level = "warning"
    else:
        level = "ok"
    return BudgetStatus(budget=to_money(budget), spent=spent,
                        remaining=to_money(budget - spent), percent=percent, level=level)


# ============================================================
# Renewal reminders
# ============================================================
SOON_DAYS = 3            # any payment this close gets a reminder
BIG_RENEWAL_DAYS = 30    # yearly / quarterly payments get a heads-up this early
TRIAL_DAYS = 3           # a free trial that turns into a paid plan: reminded at least this early


@dataclass
class Reminder:
    payment: Payment
    days_left: int        # 0 = today, 1 = tomorrow, ...
    kind: str             # "soon", "big" (a yearly / quarterly renewal coming up) or "trial" (a free trial ends)

    @property
    def when(self) -> str:
        if self.days_left == 0:
            return "today"
        if self.days_left == 1:
            return "tomorrow"
        return f"in {self.days_left} days"


def renewal_reminders(subs, today: date, soon_days: int = SOON_DAYS,
                      big_days: int = BIG_RENEWAL_DAYS) -> list[Reminder]:
    """Payments worth reminding about, soonest first:
    everything due within `soon_days`, plus yearly and quarterly renewals within
    `big_days` (the large, easy-to-forget charges). The first charge after a free
    trial is a "trial" reminder, at least TRIAL_DAYS early, so there is time to cancel."""
    trial_window = max(soon_days, TRIAL_DAYS)
    reminders = []
    for payment in upcoming_payments(subs, today, max(soon_days, big_days, trial_window)):
        days_left = (payment.date - today).days
        if getattr(payment.subscription, "trial_ends", None) == payment.date and days_left <= trial_window:
            reminders.append(Reminder(payment, days_left, "trial"))
        elif days_left <= soon_days:
            reminders.append(Reminder(payment, days_left, "soon"))
        elif payment.subscription.billing_cycle in ("yearly", "quarterly"):
            reminders.append(Reminder(payment, days_left, "big"))
    return reminders
