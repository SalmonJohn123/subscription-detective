"""Uses the course project's benchmark: the six sample subscriptions, today = 2026-12-01."""

from datetime import date
from decimal import Decimal

from app.core import analytics
from app.core.samples import sample_subscriptions

TODAY = date(2026, 12, 1)


def names(payments):
    return [p.subscription.name for p in payments]


def test_benchmark_totals():
    subs = sample_subscriptions()
    assert analytics.total_monthly(subs) == Decimal("93.24")
    assert analytics.total_annual(subs) == Decimal("1118.88")


def test_benchmark_categories_largest_first():
    result = analytics.spending_by_category(sample_subscriptions())
    assert result == {"Health": Decimal("46.49"), "Software": Decimal("28.75"), "Entertainment": Decimal("18.00")}
    assert list(result) == ["Health", "Software", "Entertainment"]


def test_benchmark_upcoming_7_days():
    # Includes today and day 7; same-day ties sorted by name; past GymPass excluded
    upcoming = analytics.upcoming_payments(sample_subscriptions(), TODAY, 7)
    assert names(upcoming) == ["StreamBox", "CloudDrive Pro", "CodeVault"]


def test_upcoming_boundaries():
    subs = sample_subscriptions()
    assert names(analytics.upcoming_payments(subs, TODAY, 0)) == ["StreamBox"]
    assert analytics.upcoming_payments(subs, TODAY, -1) == []


def test_benchmark_savings():
    result = analytics.savings_if_cancelled(sample_subscriptions(), ["streambox", "CloudDrive Pro", "Unknown"])
    assert result == {"monthly": Decimal("22.00"), "annual": Decimal("264.00")}


def test_savings_counts_duplicate_names_once():
    result = analytics.savings_if_cancelled(sample_subscriptions(), ["StreamBox", "streambox"])
    assert result["monthly"] == Decimal("12.00")


def test_empty_list():
    assert analytics.total_monthly([]) == Decimal("0.00")
    assert analytics.total_annual([]) == Decimal("0.00")
    assert analytics.spending_by_category([]) == {}
    assert analytics.upcoming_payments([], TODAY, 7) == []


def test_calendar_month():
    days = analytics.calendar_month(sample_subscriptions(), 2026, 12)
    assert sorted(d.day for d in days) == [1, 8, 15, 29]
    assert names(days[date(2026, 12, 8)]) == ["CloudDrive Pro", "CodeVault"]


def test_monthly_cash_flow_shows_real_charges():
    flow = analytics.monthly_cash_flow(sample_subscriptions(), TODAY, months=2)
    # December: StreamBox 12 + CloudDrive Pro 120 (yearly) + CodeVault 18.75 + NewsWire 6 + GymPass 45.50 (Dec 29)
    assert flow[0] == (date(2026, 12, 1), Decimal("202.25"))
    # January: monthly plans only, CloudDrive Pro is not charged again until next December
    assert flow[1] == (date(2027, 1, 1), Decimal("83.24"))


def test_budget_status_levels():
    subs = sample_subscriptions()                      # 93.24 per month
    assert analytics.budget_status(subs, None) is None
    assert analytics.budget_status(subs, Decimal("200")).level == "ok"
    assert analytics.budget_status(subs, Decimal("100")).level == "warning"
    over = analytics.budget_status(subs, Decimal("50"))
    assert over.level == "over"
    assert over.remaining == Decimal("-43.24")
