"""
Reminders about upcoming payments: in the app (the bell in the top bar) and by email.

How it fits together:
- refresh() turns the user's upcoming payments into Notification rows. Each payment
  gets at most one "soon" reminder (N days before, N chosen in Settings) and one
  "big" heads-up (30 days before a yearly or quarterly renewal). The first charge
  after a free trial gets a "trial" reminder instead, at least 3 days early. Running it again
  never makes duplicates, so it is safe to run as often as we like.
- send_reminder_email() emails the reminders that have not been emailed yet, as one
  email per user ("digest"), if the user switched reminder emails on.
- run_all() does both for every user. The server runs it every hour (see main.py),
  or an outside scheduler runs "python -m app.reminders".
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core import analytics
from app.core.service_links import cancel_link
from app.core.validation import parse_email
from app.models import Notification, User
from app.services.mailer import MailError, OutgoingEmail
from app.services.subscriptions import list_subscriptions

DAY_CHOICES = (1, 3, 7)        # "remind me N days before a payment"
BIG_DAYS = 30                  # heads-up for yearly / quarterly renewals
KEEP_DAYS = 90                 # old reminders are deleted after this many days


def _now() -> datetime:
    return datetime.now(timezone.utc)


def when(days_left: int) -> str:
    if days_left <= 0:
        return "today"
    if days_left == 1:
        return "tomorrow"
    return f"in {days_left} days"


def reminders_for(user: User, subs, today: date) -> list[analytics.Reminder]:
    """What should be reminded about right now, using the user's settings."""
    soon_days = user.remind_days if user.remind_days in DAY_CHOICES else 3
    return analytics.renewal_reminders(subs, today, soon_days=soon_days, big_days=BIG_DAYS if user.remind_big else 0)


# ---------- In the app ----------
def refresh(db: Session, user: User, today: date) -> list[Notification]:
    """Create the reminders that are due and tidy up old ones. Returns the new ones."""
    subs = list_subscriptions(db, user)
    wanted = {(r.payment.subscription.id, r.payment.date, r.kind): r for r in reminders_for(user, subs, today)}
    # Payment dates that still exist; a reminder for any other date is out of date
    # (for example, the user changed the next payment date or deleted the subscription)
    planned = {(p.subscription.id, p.date)
               for p in analytics.upcoming_payments(subs, today, max(BIG_DAYS, max(DAY_CHOICES)))}
    existing = {(n.subscription_id, n.due_date, n.kind): n
                for n in db.scalars(select(Notification).where(Notification.user_id == user.id))}

    new = []
    for key, reminder in wanted.items():
        if key not in existing:
            notification = Notification(user_id=user.id, subscription_id=key[0], due_date=key[1], kind=key[2],
                                        amount_cents=reminder.payment.subscription.cost_cents)
            db.add(notification)
            new.append(notification)
    for (subscription_id, due_date, _), notification in existing.items():
        out_of_date = due_date >= today and (subscription_id, due_date) not in planned
        if (out_of_date and notification.emailed_at is None) or due_date < today - timedelta(days=KEEP_DAYS):
            db.delete(notification)
    try:
        db.commit()
    except IntegrityError:          # another request made the same reminders at the same moment
        db.rollback()
        return []
    return new


def unread_count(db: Session, user: User) -> int:
    return db.scalar(select(func.count()).select_from(Notification)
                     .where(Notification.user_id == user.id, Notification.read_at.is_(None))) or 0


def list_recent(db: Session, user: User, today: date, limit: int = 50) -> list[Notification]:
    """Upcoming payments first, soonest at the top; then past ones, most recent first."""
    items = list(db.scalars(select(Notification).where(Notification.user_id == user.id)
                            .order_by(Notification.due_date.desc(), Notification.id.desc()).limit(limit)))
    upcoming = sorted((n for n in items if n.due_date >= today), key=lambda n: (n.due_date, n.kind != "soon", n.id))
    return upcoming + [n for n in items if n.due_date < today]


def mark_read(db: Session, user: User, ids: list[int] | None = None) -> int:
    """Mark these (or all) of the user's reminders as read. Returns how many changed."""
    query = select(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))
    if ids is not None:
        query = query.where(Notification.id.in_(ids))
    changed = 0
    for notification in db.scalars(query):
        notification.read_at = _now()
        changed += 1
    db.commit()
    return changed


# ---------- Settings ----------
def update_settings(db: Session, user: User, *, email, remind_email: bool, remind_days, remind_big: bool) -> dict:
    """Save reminder settings. Returns {field: message} for problems (nothing saved then)."""
    errors = {}
    try:
        clean_email = parse_email(email)
    except ValueError as error:
        errors["email"], clean_email = str(error), None
    try:
        days = int(remind_days)
        if days not in DAY_CHOICES:
            raise ValueError
    except (TypeError, ValueError):
        errors["remind_days"], days = f"Choose {', '.join(map(str, DAY_CHOICES))} days.", 3
    if remind_email and not clean_email and "email" not in errors:
        errors["email"] = "Enter an email address to get reminder emails."
    if errors:
        return errors
    user.email, user.remind_email, user.remind_days, user.remind_big = clean_email, bool(remind_email), days, bool(remind_big)
    db.commit()
    return {}


# ---------- Email ----------
def _line_parts(notification: Notification, today: date) -> tuple[str, str, str]:
    sub = notification.subscription
    days_left = (notification.due_date - today).days
    day = f"{notification.due_date:%a, %b} {notification.due_date.day}"
    if notification.kind == "trial":
        text = (f"{sub.name}: free trial ends {when(days_left)} ({day}), then ${notification.amount:,.2f} "
                f"{sub.billing_cycle}. Cancel before then if you don't want it.")
        return sub.name, text, cancel_link(sub.name).url
    text = f"{sub.name}: ${notification.amount:,.2f} {when(days_left)} ({day})"
    if notification.kind == "big":
        text += f" - {sub.billing_cycle} renewal"
    return sub.name, text, cancel_link(sub.name).url


def compose_email(user: User, notifications: list[Notification], today: date, base_url: str) -> OutgoingEmail:
    first = notifications[0]
    if len(notifications) == 1:
        days_left = (first.due_date - today).days
        if first.kind == "trial":
            subject = f"Your {first.subscription.name} free trial ends {when(days_left)} (then ${first.amount:,.2f})"
        else:
            prefix = "Heads-up: " if first.kind == "big" else ""
            subject = f"{prefix}{first.subscription.name} renews {when(days_left)} (${first.amount:,.2f})"
    else:
        subject = f"{len(notifications)} subscription payments coming up"
    total = sum(n.amount for n in notifications)
    parts = [_line_parts(n, today) for n in notifications]
    settings_url = f"{base_url}/settings"

    text = "\n".join(
        ["Coming up:", ""]
        + [f"- {line}\n  Cancel or manage: {url}" for _, line, url in parts]
        + ["", f"Total: ${total:,.2f}", "", f"Your subscriptions: {base_url}/subscriptions",
           f"Change or stop these emails: {settings_url}"])
    rows = "".join(
        f'<li style="margin:6px 0">{html.escape(line)} &middot; '
        f'<a href="{html.escape(url)}">Cancel or manage</a></li>' for _, line, url in parts)
    html_body = (
        '<div style="font-family:system-ui,sans-serif;font-size:15px;color:#1d2433">'
        f'<p>Coming up:</p><ul style="padding-left:18px">{rows}</ul>'
        f'<p><strong>Total: ${total:,.2f}</strong></p>'
        f'<p><a href="{html.escape(base_url)}/subscriptions">Your subscriptions</a> &middot; '
        f'<a href="{html.escape(settings_url)}">Change or stop these emails</a></p></div>')
    return OutgoingEmail(to=user.email or "", subject=subject, text=text, html=html_body)


def pending_email(db: Session, user: User, today: date) -> list[Notification]:
    return list(db.scalars(select(Notification).where(
        Notification.user_id == user.id, Notification.emailed_at.is_(None), Notification.due_date >= today,
    ).order_by(Notification.due_date, Notification.id)))


def send_reminder_email(db: Session, user: User, mailer, today: date, base_url: str) -> int:
    """Email the reminders not emailed yet, if the user wants emails. Returns how many.
    Raises MailError if sending failed (they will be tried again next time)."""
    if not (user.remind_email and user.email):
        return 0
    notifications = pending_email(db, user, today)
    if not notifications:
        return 0
    mailer.send(compose_email(user, notifications, today, base_url))
    for notification in notifications:
        notification.emailed_at = _now()
    db.commit()
    return len(notifications)


def send_test_email(user: User, mailer, base_url: str) -> None:
    if not user.email:
        raise MailError("Save an email address first.")
    mailer.send(OutgoingEmail(
        to=user.email, subject="Test email from Subscription Detective",
        text=f"It works! Reminder emails will arrive at this address.\n\nSettings: {base_url}/settings",
        html=f'<p>It works! Reminder emails will arrive at this address.</p>'
             f'<p><a href="{html.escape(base_url)}/settings">Settings</a></p>'))


# ---------- Everyone ----------
@dataclass
class RunReport:
    users: int = 0
    created: int = 0
    emailed: int = 0
    errors: list[str] = field(default_factory=list)


def run_all(session_factory: sessionmaker, today: date, mailer, base_url: str) -> RunReport:
    """Make reminders and send emails for every user. Safe to run again at any time."""
    report = RunReport()
    with session_factory() as db:
        for user in db.scalars(select(User).order_by(User.id)).all():
            report.users += 1
            report.created += len(refresh(db, user, today))
            try:
                report.emailed += send_reminder_email(db, user, mailer, today, base_url)
            except MailError as error:
                db.rollback()
                report.errors.append(f"{user.username}: {error}")
    return report
