"""
Export upcoming payments as an iCalendar (.ics) file, the format that Google
Calendar, Apple Calendar and Outlook all import.

Each payment becomes an all-day event with an optional reminder (an "alarm")
a few days before. We write one event per payment for the next 12 months
instead of a repeating rule, so the dates match the app exactly (for example a
plan billed on the 31st is charged on Feb 28, which calendar repeat rules
cannot express simply).

Format details (RFC 5545): lines end with CRLF, long lines are "folded" onto
continuation lines starting with a space, and commas, semicolons, backslashes
and newlines in text are escaped with a backslash.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from app.core.analytics import payments_between
from app.core.billing import add_months

ALARM_CHOICES = (0, 1, 3, 7)      # days before the payment; 0 = no reminder
REMINDER_HOUR = 9                 # reminders go off at 09:00 on that day


def _escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def _fold(line: str) -> str:
    """Split a line into pieces of at most 75 bytes (never inside a UTF-8 character)."""
    pieces, current = [], ""
    for char in line:
        limit = 75 if not pieces else 74          # continuation lines start with a space
        if len((current + char).encode("utf-8")) > limit:
            pieces.append(current)
            current = char
        else:
            current += char
    pieces.append(current)
    return "\r\n ".join(pieces)


def _trigger(days_before: int) -> str:
    """Alarm time relative to the start (midnight) of the all-day event.
    3 days before at 09:00 = 2 days and 15 hours before midnight -> "-P2DT15H"."""
    hours_before = days_before * 24 - REMINDER_HOUR
    days, hours = divmod(hours_before, 24)
    return f"-P{days}DT{hours}H" if days else f"-PT{hours}H"


def build_ics(subs, today: date, alarm_days: int = 3, months: int = 12,
              now: datetime | None = None) -> str:
    """The .ics text for every payment from today through the next `months` months."""
    if alarm_days not in ALARM_CHOICES:
        raise ValueError(f"alarm_days must be one of {ALARM_CHOICES}.")
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    end = add_months(today, months) - timedelta(days=1)

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Subscription Detective//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Subscription renewals",
    ]
    for payment in payments_between(subs, today, end):
        sub = payment.subscription
        title = f"{sub.name} renews (${payment.amount:,.2f})"
        key = getattr(sub, "id", None) or sub.name.lower().replace(" ", "-")
        lines += [
            "BEGIN:VEVENT",
            f"UID:sub-{key}-{payment.date:%Y%m%d}@subscription-detective",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{payment.date:%Y%m%d}",
            f"DTEND;VALUE=DATE:{payment.date + timedelta(days=1):%Y%m%d}",
            f"SUMMARY:{_escape(title)}",
            f"DESCRIPTION:{_escape(f'{sub.billing_cycle.capitalize()} plan, {sub.category}.')}",
            "TRANSP:TRANSPARENT",          # shows as "free", not "busy"
        ]
        if alarm_days:
            lines += [
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_escape(title)}",
                f"TRIGGER:{_trigger(alarm_days)}",
                "END:VALARM",
            ]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
