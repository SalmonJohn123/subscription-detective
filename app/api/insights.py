"""Budget, renewal reminders, calendar and cash flow endpoints (all require sign-in)."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.services import notifications
from app.api.schemas import (BudgetIn, BudgetOut, BudgetStatusOut, CalendarDayOut, CalendarOut,
                             CashFlowMonthOut, PaymentOut, ReminderOut)
from app.core import analytics
from app.core.ics import ALARM_CHOICES, build_ics
from app.core.validation import parse_month
from app.db import get_db
from app.deps import get_today, require_api_user
from app.models import User
from app.services.subscriptions import list_subscriptions
from app.services.users import set_budget

router = APIRouter(prefix="/api", tags=["insights"])


def payment_out(p: analytics.Payment) -> PaymentOut:
    return PaymentOut(date=p.date, subscription_id=p.subscription.id, name=p.subscription.name, amount=p.amount)


def _budget_out(db: Session, user: User) -> BudgetOut:
    status = analytics.budget_status(list_subscriptions(db, user), user.monthly_budget)
    return BudgetOut(monthly_budget=user.monthly_budget,
                     status=BudgetStatusOut(**asdict(status)) if status else None)


@router.get("/budget", response_model=BudgetOut)
def get_budget(user: User = Depends(require_api_user), db: Session = Depends(get_db)):
    """Your monthly budget and how your average monthly spending compares."""
    return _budget_out(db, user)


@router.put("/budget", response_model=BudgetOut)
def put_budget(body: BudgetIn, user: User = Depends(require_api_user), db: Session = Depends(get_db)):
    """Set the monthly budget (send null to remove it)."""
    try:
        set_budget(db, user, body.monthly_budget)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return _budget_out(db, user)


@router.get("/reminders", response_model=list[ReminderOut])
def reminders(user: User = Depends(require_api_user), db: Session = Depends(get_db),
              today: date = Depends(get_today)):
    """Payments due within 3 days, plus yearly / quarterly renewals within 30 days."""
    return [
        ReminderOut(date=r.payment.date, days_left=r.days_left, kind=r.kind,
                    subscription_id=r.payment.subscription.id, name=r.payment.subscription.name,
                    amount=r.payment.amount)
        for r in notifications.reminders_for(user, list_subscriptions(db, user), today)
    ]


@router.get("/calendar", response_model=CalendarOut)
def calendar(month: str | None = Query(None, description="YYYY-MM; defaults to this month"),
             user: User = Depends(require_api_user), db: Session = Depends(get_db),
             today: date = Depends(get_today)):
    """Every payment in one calendar month, grouped by day."""
    try:
        year, month_number = parse_month(month) if month else (today.year, today.month)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    by_day = analytics.calendar_month(list_subscriptions(db, user), year, month_number)
    days = [CalendarDayOut(date=day, total=sum((p.amount for p in payments), Decimal(0)),
                           payments=[payment_out(p) for p in payments])
            for day, payments in sorted(by_day.items())]
    return CalendarOut(month=f"{year:04d}-{month_number:02d}",
                       total=sum((d.total for d in days), Decimal(0)), days=days)


@router.get("/cashflow", response_model=list[CashFlowMonthOut])
def cash_flow(months: int = Query(12, ge=1, le=36), user: User = Depends(require_api_user),
              db: Session = Depends(get_db), today: date = Depends(get_today)):
    """What will actually be charged in each of the coming months (from today)."""
    flow = analytics.monthly_cash_flow(list_subscriptions(db, user), today, months)
    return [CashFlowMonthOut(month=f"{m:%Y-%m}", amount=amount) for m, amount in flow]


def ics_response(subs, today: date, alarm_days: int) -> Response:
    if alarm_days not in ALARM_CHOICES:
        raise HTTPException(status_code=422, detail=f"alarm_days must be one of {list(ALARM_CHOICES)}.")
    return Response(
        content=build_ics(subs, today, alarm_days),
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="subscription-renewals.ics"'},
    )


@router.get("/calendar.ics", response_class=Response,
            responses={200: {"content": {"text/calendar": {}}, "description": "An iCalendar file"}})
def calendar_file(alarm_days: int = Query(3, description="Reminder this many days before: 0, 1, 3 or 7"),
                  user: User = Depends(require_api_user), db: Session = Depends(get_db),
                  today: date = Depends(get_today)):
    """Download the next 12 months of payments for Google / Apple / Outlook calendar."""
    return ics_response(list_subscriptions(db, user), today, alarm_days)
