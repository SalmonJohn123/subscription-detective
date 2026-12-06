"""Reminders, budget/month parsing, the .ics file builder and chart geometry (no web server needed)."""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from app.core.analytics import monthly_cash_flow, renewal_reminders
from app.core.ics import build_ics
from app.core.samples import sample_subscriptions
from app.core.types import SubscriptionData
from app.core.validation import parse_budget, parse_month
from app.web.charts import cash_flow_chart, nice_step

TODAY = date(2026, 12, 1)
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


# ---------- Reminders ----------
def test_reminders_for_samples():
    reminders = renewal_reminders(sample_subscriptions(), TODAY)
    summary = [(r.payment.subscription.name, r.days_left, r.kind, r.when) for r in reminders]
    assert summary == [
        ("StreamBox", 0, "soon", "today"),
        # monthly CodeVault (also Dec 8) is a week away: no reminder yet,
        # but the yearly CloudDrive Pro renewal gets an early heads-up
        ("CloudDrive Pro", 7, "big", "in 7 days"),
    ]


def test_reminder_wording():
    subs = [SubscriptionData("A", Decimal("1"), "monthly", "Other", date(2026, 12, 2)),
            SubscriptionData("B", Decimal("1"), "monthly", "Other", date(2026, 12, 4))]
    assert [r.when for r in renewal_reminders(subs, TODAY)] == ["tomorrow", "in 3 days"]


def test_yearly_renewal_beyond_30_days_is_not_reminded():
    subs = [SubscriptionData("Far", Decimal("50"), "yearly", "Other", date(2027, 1, 5))]
    assert renewal_reminders(subs, TODAY) == []


# ---------- Parsing ----------
def test_parse_budget():
    assert parse_budget("") is None
    assert parse_budget(None) is None
    assert parse_budget("$1,200") == Decimal("1200.00")
    with pytest.raises(ValueError, match="Budget"):
        parse_budget("-5")


@pytest.mark.parametrize("text, expected", [("2026-12", (2026, 12)), ("2027-01", (2027, 1))])
def test_parse_month(text, expected):
    assert parse_month(text) == expected


@pytest.mark.parametrize("text", ["", "2026-13", "2026-1", "26-12", "1999-12", "abcd-ef", None])
def test_parse_month_rejects(text):
    with pytest.raises(ValueError):
        parse_month(text)


# ---------- iCalendar file ----------
def unfold(ics: str) -> list[str]:
    return ics.replace("\r\n ", "").split("\r\n")


def test_ics_contains_a_year_of_payments():
    ics = build_ics(sample_subscriptions(), TODAY, alarm_days=3, now=NOW)
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert ics.endswith("END:VCALENDAR\r\n")
    assert "\n" not in ics.replace("\r\n", "")           # every line ends with CRLF
    lines = unfold(ics)
    # Dec 1 2026 - Nov 30 2027: four monthly plans x 12, MedApp x 11 (starts Jan), CloudDrive x 1
    assert lines.count("BEGIN:VEVENT") == 60
    assert "SUMMARY:CloudDrive Pro renews ($120.00)" in lines
    assert "DTSTART;VALUE=DATE:20261208" in lines
    assert "DTEND;VALUE=DATE:20261209" in lines
    assert "TRIGGER:-P2DT15H" in lines                   # 3 days before, at 09:00
    assert "DTSTAMP:20261201T120000Z" in lines
    # a plan whose stored date is in the past (GymPass, Nov 29) starts at its next renewal
    assert "DTSTART;VALUE=DATE:20261129" not in lines
    assert "DTSTART;VALUE=DATE:20261229" in lines


def test_ics_alarm_choices():
    subs = sample_subscriptions()[:1]
    assert "TRIGGER:-PT15H" in build_ics(subs, TODAY, alarm_days=1, now=NOW)
    assert "VALARM" not in build_ics(subs, TODAY, alarm_days=0, now=NOW)
    with pytest.raises(ValueError):
        build_ics(subs, TODAY, alarm_days=5)


def test_ics_escapes_text_and_folds_long_lines():
    long_name = "Super Long Streaming Service Name, Premium; Family Plan " + "é" * 30
    subs = [SubscriptionData(long_name, Decimal("9.99"), "yearly", "Other", date(2026, 12, 10))]
    ics = build_ics(subs, TODAY, now=NOW)
    for line in ics.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75
    summary = next(line for line in unfold(ics) if line.startswith("SUMMARY:"))
    assert "Name\\, Premium\\; Family" in summary
    assert summary.endswith("é" * 30 + " renews ($9.99)")


def test_ics_month_end_dates_match_the_app():
    subs = [SubscriptionData("Edge", Decimal("5"), "monthly", "Other", date(2027, 1, 31))]
    lines = unfold(build_ics(subs, TODAY, now=NOW))
    starts = [line[-8:] for line in lines if line.startswith("DTSTART")]
    assert starts[:3] == ["20270131", "20270228", "20270331"]


# ---------- Chart geometry ----------
def test_nice_step():
    assert nice_step(93) == 50
    assert nice_step(400) == 100
    assert nice_step(0) == 1


def test_cash_flow_chart():
    points = monthly_cash_flow(sample_subscriptions(), TODAY, 12)
    chart = cash_flow_chart(points, Decimal("100"))
    assert len(chart["bars"]) == 12
    assert chart["total"] == sum(v for _, v in points)
    labeled = [bar for bar in chart["bars"] if bar.show_value]
    assert len(labeled) == 1 and labeled[0].value == Decimal("202.25")   # December, with the yearly plan
    assert [bar.over_budget for bar in chart["bars"]][:2] == [True, False]
    assert chart["bars"][0].tick == "Dec ’26" and chart["bars"][1].tick == "Jan ’27"
    assert chart["bars"][2].tick == "Feb"
    # every bar fits inside the drawing and is at most 24 units wide
    for bar in chart["bars"]:
        assert bar.width <= 24
        assert chart["left"] <= bar.x and bar.x + bar.width <= chart["right"]
        assert 0 < bar.y <= chart["baseline"]
    assert chart["budget"]["y"] < chart["baseline"]


def test_chart_with_no_spending():
    points = [(date(2026, 12, 1), Decimal("0"))]
    chart = cash_flow_chart(points, None)
    assert chart["bars"][0].path == ""
    assert chart["budget"] is None
