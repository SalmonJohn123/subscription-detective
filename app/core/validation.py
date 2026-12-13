"""
Input validation. Each function either returns a clean value or raises
ValueError with a message that can be shown directly to the user.

Used by the web forms, the JSON API, and the CSV / email importers, so the
rules are the same everywhere.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from app.core.billing import CYCLES

MAX_NAME_LENGTH = 60
MAX_CATEGORY_LENGTH = 40
MAX_COST = Decimal("100000")


def clean_name(text) -> str:
    """A subscription name: not empty, at most MAX_NAME_LENGTH characters."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Name cannot be empty.")
    name = " ".join(text.split())          # trim and collapse repeated spaces
    if len(name) > MAX_NAME_LENGTH:
        raise ValueError(f"Name must be at most {MAX_NAME_LENGTH} characters.")
    return name


def clean_category(text) -> str:
    """A category: not empty, at most MAX_CATEGORY_LENGTH characters."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Category cannot be empty.")
    category = " ".join(text.split())
    if len(category) > MAX_CATEGORY_LENGTH:
        raise ValueError(f"Category must be at most {MAX_CATEGORY_LENGTH} characters.")
    return category


def _decimal_point(text: str) -> str:
    """Write a number with "." as the decimal point and no thousands separators.

    Many countries write 15,49 for 15.49 (and Excel saves it that way there), so:
      "1,299.50" -> "1299.50"   (US: comma groups thousands, dot is the decimal point)
      "1.299,50" -> "1299.50"   (Europe: the other way round; the last one is the decimal point)
      "15,49"    -> "15.49"     (a comma followed by 1 or 2 digits is a decimal comma)
      "1,299"    -> "1299"      (followed by 3 digits: thousands)
    """
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):            # 1.299,50
            return text.replace(".", "").replace(",", ".")
        return text.replace(",", "")                     # 1,299.50
    if text.count(",") == 1:
        whole, _, fraction = text.partition(",")
        if fraction.isdigit() and len(fraction) <= 2:    # 15,49 or 15,5
            return f"{whole}.{fraction}"
    return text.replace(",", "")


def parse_cost(value) -> Decimal:
    """A price greater than 0 with at most 2 decimal places, e.g. "12.99" -> Decimal("12.99")."""
    if isinstance(value, bool) or value is None:
        raise ValueError("Cost must be a number.")
    text = _decimal_point(str(value).strip().lstrip("$").strip())
    try:
        cost = Decimal(text)
    except InvalidOperation:
        raise ValueError("Cost must be a number, e.g. 12.99.") from None
    if not cost.is_finite() or cost <= 0:
        raise ValueError("Cost must be greater than 0.")
    if cost > MAX_COST:
        raise ValueError(f"Cost must be at most {MAX_COST:,}.")
    if cost != cost.quantize(Decimal("0.01")):
        raise ValueError("Cost can have at most 2 decimal places.")
    return cost.quantize(Decimal("0.01"))


def parse_cycle(text) -> str:
    """One of the supported billing cycles (case-insensitive input)."""
    cycle = str(text or "").strip().lower()
    if cycle not in CYCLES:
        raise ValueError(f"Billing cycle must be one of: {', '.join(CYCLES)}.")
    return cycle


def parse_date(value) -> date:
    """A real calendar date in strict YYYY-MM-DD format (date objects are accepted as-is)."""
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if len(text) != 10:
        raise ValueError("Date must use the format YYYY-MM-DD, e.g. 2026-12-01.")
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(f"{text} is not a valid date.") from None


def parse_budget(value) -> Decimal | None:
    """A monthly budget: empty means "no budget" (None), otherwise like a cost."""
    if value is None or str(value).strip() == "":
        return None
    try:
        return parse_cost(value)
    except ValueError as error:
        raise ValueError(str(error).replace("Cost", "Budget", 1)) from None


def parse_month(text) -> tuple[int, int]:
    """ "2026-12" -> (2026, 12). Years 2000-2100 only."""
    value = str(text or "").strip()
    try:
        if len(value) != 7 or value[4] != "-":
            raise ValueError
        year, month = int(value[:4]), int(value[5:])
    except ValueError:
        raise ValueError("Month must look like YYYY-MM, e.g. 2026-12.") from None
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise ValueError("Month must be between 2000-01 and 2100-12.")
    return year, month


MAX_EMAIL_LENGTH = 254


def parse_email(value) -> str | None:
    """An email address for reminders: empty means "none" (None). A simple check
    (something@something.something, no spaces); the real test is whether mail arrives."""
    text = str(value or "").strip()
    if not text:
        return None
    local, at, domain = text.rpartition("@")
    if (len(text) > MAX_EMAIL_LENGTH or not at or not local or "@" in local or "." not in domain.strip(".")
            or domain.startswith(".") or domain.endswith(".") or any(ch.isspace() or ch in "<>,;\"()[]" for ch in text)):
        raise ValueError("Enter a valid email address, e.g. you@example.com.")
    return local + "@" + domain.lower()          # the domain part is not case-sensitive
