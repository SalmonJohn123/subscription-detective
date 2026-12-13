"""Calendar page, calendar file download, and settings (monthly budget, reminders)."""

from __future__ import annotations

import calendar as calendar_lib
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.api.insights import ics_response
from app.core import analytics
from app.core.billing import add_months
from app.core.ics import ALARM_CHOICES
from app.core.validation import parse_month
from app.db import get_db
from app.deps import get_today, require_web_user
from app.models import User
from app.security import read_form
from app.core.email_scan import NOT_SUBSCRIPTION_DOMAINS
from app.services import notifications, skipped_senders
from app.services.mailer import MailError
from app.services.subscriptions import list_subscriptions
from app.services.users import set_budget
from app.web.templating import flash, render

router = APIRouter(include_in_schema=False)

WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]


@router.get("/calendar", response_class=HTMLResponse)
def calendar_page(request: Request, month: str = "", user: User = Depends(require_web_user),
                  db: Session = Depends(get_db), today: date = Depends(get_today)):
    try:
        year, month_number = parse_month(month)
    except ValueError:                      # missing or invalid -> this month
        year, month_number = today.year, today.month
    first = date(year, month_number, 1)

    by_day = analytics.calendar_month(list_subscriptions(db, user), year, month_number)
    weeks = [
        [{"date": day, "in_month": day.month == month_number, "is_today": day == today,
          "payments": by_day.get(day, []) if day.month == month_number else []}
         for day in week]
        for week in calendar_lib.Calendar(firstweekday=6).monthdatescalendar(year, month_number)
    ]
    payments = [p for day in sorted(by_day) for p in by_day[day]]
    return render(request, "calendar.html", {
        "first": first, "weeks": weeks, "weekdays": WEEKDAYS, "payments": payments,
        "total": sum((p.amount for p in payments), Decimal(0)),
        "prev_month": f"{add_months(first, -1):%Y-%m}", "next_month": f"{add_months(first, 1):%Y-%m}",
        "this_month": f"{today:%Y-%m}", "alarm_choices": ALARM_CHOICES,
    }, user=user)


@router.get("/calendar.ics")
def calendar_download(alarm_days: int = 3, user: User = Depends(require_web_user),
                      db: Session = Depends(get_db), today: date = Depends(get_today)):
    return ics_response(list_subscriptions(db, user), today, alarm_days)


def _settings_page(request, db, user, *, budget_value=None, budget_error=None, reminder_form=None,
                   reminder_errors=None, status_code=200):
    budget = user.monthly_budget
    if budget_value is None:
        budget_value = f"{budget:.2f}" if budget is not None else ""
    reminder_form = reminder_form or {"email": user.email or "", "remind_email": user.remind_email,
                                      "remind_days": user.remind_days, "remind_big": user.remind_big}
    return render(request, "settings.html", {
        "budget_value": budget_value, "error": budget_error,
        "status": analytics.budget_status(list_subscriptions(db, user), budget),
        "reminder": reminder_form, "reminder_errors": reminder_errors or {},
        "day_choices": notifications.DAY_CHOICES, "mail_mode": request.app.state.mailer.description,
        "skipped_yours": skipped_senders.list_yours(db, user), "skipped_built_in": sorted(NOT_SUBSCRIPTION_DOMAINS),
    }, user=user, status_code=status_code)


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, user: User = Depends(require_web_user), db: Session = Depends(get_db)):
    return _settings_page(request, db, user)


@router.post("/settings/budget", response_class=HTMLResponse)
async def save_budget(request: Request, user: User = Depends(require_web_user), db: Session = Depends(get_db)):
    form = await read_form(request)
    try:
        set_budget(db, user, form.get("monthly_budget", ""))
    except ValueError as error:
        return _settings_page(request, db, user, budget_value=form.get("monthly_budget", ""),
                              budget_error=str(error), status_code=400)
    flash(request, "Budget removed." if user.monthly_budget is None
          else f"Monthly budget set to ${user.monthly_budget:,.2f}.")
    return RedirectResponse("/", status_code=303)


@router.post("/settings/reminders", response_class=HTMLResponse)
async def save_reminders(request: Request, user: User = Depends(require_web_user),
                         db: Session = Depends(get_db), today: date = Depends(get_today)):
    form = await read_form(request)
    values = {"email": form.get("email", ""), "remind_email": form.get("remind_email") == "1",
              "remind_days": form.get("remind_days", "3"), "remind_big": form.get("remind_big") == "1"}
    errors = notifications.update_settings(db, user, **values)
    if errors:
        return _settings_page(request, db, user, reminder_form=values, reminder_errors=errors, status_code=400)
    notifications.refresh(db, user, today)
    flash(request, "Reminder settings saved." + (f" Reminder emails go to {user.email}." if user.remind_email else ""))
    return RedirectResponse("/settings#reminders", status_code=303)


@router.post("/settings/skipped-senders")
async def add_skipped_sender(request: Request, user: User = Depends(require_web_user), db: Session = Depends(get_db)):
    form = await read_form(request)
    value = form.get("domain", "")
    domain = skipped_senders.clean_domain(value)
    if domain is None:
        flash(request, "Enter a sender's domain, e.g. lenscrafters.com, or their email address.", kind="error")
        return RedirectResponse("/settings#skipped-senders", status_code=303)
    if domain in NOT_SUBSCRIPTION_DOMAINS:
        flash(request, f"{domain} is always skipped.")
        return RedirectResponse("/settings#skipped-senders", status_code=303)
    try:
        added = skipped_senders.add(db, user, [value])
    except ValueError as error:
        flash(request, str(error), kind="error")
    else:
        flash(request, f"Email scans will skip {added[0]}." if added else "That sender is already skipped.")
    return RedirectResponse("/settings#skipped-senders", status_code=303)


@router.post("/settings/skipped-senders/remove")
async def remove_skipped_sender(request: Request, user: User = Depends(require_web_user), db: Session = Depends(get_db)):
    form = await read_form(request)
    domain = form.get("domain", "")
    if skipped_senders.remove(db, user, domain):
        flash(request, f"Email scans will look at {domain} again.")
    return RedirectResponse("/settings#skipped-senders", status_code=303)


@router.post("/settings/reminders/test")
async def send_test(request: Request, user: User = Depends(require_web_user)):
    await read_form(request)                       # checks the CSRF token
    try:
        notifications.send_test_email(user, request.app.state.mailer, request.app.state.settings.base_url)
    except MailError as error:
        flash(request, str(error), kind="error")
    else:
        flash(request, f"Test email sent to {user.email}. {request.app.state.mailer.description}")
    return RedirectResponse("/settings#reminders", status_code=303)
