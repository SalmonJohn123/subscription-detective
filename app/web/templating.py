"""
Jinja2 template setup, plus small helpers ("filters") usable inside templates,
for example {{ amount | money }} -> $1,118.88
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app import __version__
from app.core.billing import to_money
from app.core.service_links import cancel_link
from app.models import User
from app.security import csrf_token
from app.services.notifications import unread_count

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"

templates = Jinja2Templates(directory=TEMPLATE_DIR)


def money(value) -> str:
    """Decimal("1118.88") -> "$1,118.88"."""
    if value is None:
        return "-"
    amount = to_money(Decimal(value))
    sign = "-" if amount < 0 else ""
    return f"{sign}${abs(amount):,.2f}"


def nice_date(value: date) -> str:
    """date(2026, 12, 1) -> "Dec 1, 2026"."""
    return f"{value:%b} {value.day}, {value.year}"


templates.env.filters["money"] = money
templates.env.filters["nice_date"] = nice_date
templates.env.globals["app_version"] = __version__
templates.env.globals["csrf_token"] = csrf_token
templates.env.globals["cancel_link"] = cancel_link


# ============================================================
# Flash messages: a short note shown once on the next page,
# e.g. "Netflix was added." after a form redirects.
# ============================================================
def flash(request: Request, message: str, kind: str = "success") -> None:
    request.session.setdefault("flashes", []).append([kind, message])


def pop_flashes(request: Request) -> list[list[str]]:
    return request.session.pop("flashes", [])


def render(request: Request, template: str, context: dict | None = None,
           user: User | None = None, status_code: int = 200):
    """Render a page. Every page gets the signed-in user, any flash messages and,
    for the bell in the top bar, the number of unread reminders."""
    full_context = {"user": user, "flashes": pop_flashes(request), "unread_notifications": 0}
    if user is not None:
        with request.app.state.session_factory() as db:
            full_context["unread_notifications"] = unread_count(db, user)
    full_context.update(context or {})
    return templates.TemplateResponse(request, template, full_context, status_code=status_code)
