"""Calendar page, calendar file download, and settings (monthly budget)."""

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


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, user: User = Depends(require_web_user), db: Session = Depends(get_db)):
    budget = user.monthly_budget
    return render(request, "settings.html", {
        "budget_value": f"{budget:.2f}" if budget is not None else "", "error": None,
        "status": analytics.budget_status(list_subscriptions(db, user), budget),
    }, user=user)


@router.post("/settings/budget", response_class=HTMLResponse)
async def save_budget(request: Request, user: User = Depends(require_web_user), db: Session = Depends(get_db)):
    form = await read_form(request)
    try:
        set_budget(db, user, form.get("monthly_budget", ""))
    except ValueError as error:
        return render(request, "settings.html", {
            "budget_value": form.get("monthly_budget", ""), "error": str(error),
            "status": analytics.budget_status(list_subscriptions(db, user), user.monthly_budget),
        }, user=user, status_code=400)
    flash(request, "Budget removed." if user.monthly_budget is None
          else f"Monthly budget set to ${user.monthly_budget:,.2f}.")
    return RedirectResponse("/", status_code=303)
