"""Web pages."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.core import analytics
from app.core.samples import sample_subscriptions
from app.web.templating import templates

router = APIRouter(include_in_schema=False)    # pages are not part of the JSON API docs

# The sample data is dated around this day (the course project's reference date)
SAMPLE_TODAY = date(2026, 12, 1)


@router.get("/", response_class=HTMLResponse)
def home(request: Request):
    """Landing page with a preview built from the sample subscriptions."""
    subs = sample_subscriptions()
    by_category = analytics.spending_by_category(subs)
    biggest = max(by_category.values()) if by_category else 1
    context = {
        "total_monthly": analytics.total_monthly(subs),
        "total_annual": analytics.total_annual(subs),
        "count": len(subs),
        # (category, amount, bar width in %) for the bar chart
        "categories": [(c, amount, round(amount / biggest * 100)) for c, amount in by_category.items()],
        "upcoming": analytics.upcoming_payments(subs, SAMPLE_TODAY, 7),
        "sample_today": SAMPLE_TODAY,
    }
    return templates.TemplateResponse(request, "home.html", context)
