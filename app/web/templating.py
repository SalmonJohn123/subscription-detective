"""
Jinja2 template setup, plus small helpers ("filters") usable inside templates,
for example {{ amount | money }} -> $1,118.88
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi.templating import Jinja2Templates

from app import __version__
from app.core.billing import to_money

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"

templates = Jinja2Templates(directory=TEMPLATE_DIR)


def money(value) -> str:
    """Decimal("1118.88") -> "$1,118.88"."""
    if value is None:
        return "-"
    return f"${to_money(Decimal(value)):,.2f}"


def nice_date(value: date) -> str:
    """date(2026, 12, 1) -> "Dec 1, 2026"."""
    return f"{value:%b} {value.day}, {value.year}"


templates.env.filters["money"] = money
templates.env.filters["nice_date"] = nice_date
templates.env.globals["app_version"] = __version__
