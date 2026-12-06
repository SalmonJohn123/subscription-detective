"""Home page: a public landing page, or the dashboard when signed in."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core import analytics
from app.core.samples import sample_subscriptions
from app.db import get_db
from app.deps import current_user, get_today
from app.models import User
from app.services import notifications
from app.services.subscriptions import list_subscriptions
from app.web.charts import cash_flow_chart
from app.web.templating import render

router = APIRouter(include_in_schema=False)    # pages are not part of the JSON API docs

# The sample data is dated around this day (the course project's reference date)
SAMPLE_TODAY = date(2026, 12, 1)


def spending_overview(subs, today: date) -> dict:
    """Numbers shown on both the landing preview and the dashboard."""
    by_category = analytics.spending_by_category(subs)
    biggest = max(by_category.values()) if by_category else 1
    return {
        "total_monthly": analytics.total_monthly(subs),
        "total_annual": analytics.total_annual(subs),
        "count": len(subs),
        # (category, amount, bar width in %) for the bar chart
        "categories": [(c, amount, round(amount / biggest * 100)) for c, amount in by_category.items()],
        "upcoming": analytics.upcoming_payments(subs, today, 7),
        "today": today,
    }


@router.get("/", response_class=HTMLResponse)
def home(request: Request, user: User | None = Depends(current_user),
         db: Session = Depends(get_db), today: date = Depends(get_today)):
    if user is None:
        return render(request, "home.html", spending_overview(sample_subscriptions(), SAMPLE_TODAY))
    notifications.refresh(db, user, today)       # so the bell is up to date
    subs = list_subscriptions(db, user)
    context = spending_overview(subs, today)
    context.update({
        "budget": analytics.budget_status(subs, user.monthly_budget),
        "reminders": notifications.reminders_for(user, subs, today),
        "chart": cash_flow_chart(analytics.monthly_cash_flow(subs, today, 12), user.monthly_budget),
    })
    return render(request, "dashboard.html", context, user=user)
