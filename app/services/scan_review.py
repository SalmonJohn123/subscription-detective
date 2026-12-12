"""
Turn scan results into suggestions for one user: which ones are new, which are
already in their list (maybe at a different price), and which were cancelled.
Nothing is added here: the user picks what to add.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.core.billing import to_money
from app.core.email_scan import Candidate, MailMessage, scan
from app.core.service_links import find_service
from app.models import Subscription, User
from app.services import subscriptions as service
from app.services.ai_check import AiChecker, CheckResult


@dataclass
class Suggestion:
    candidate: Candidate
    status: str                  # "new", "tracked" (already in your list) or "cancelled"
    category: str
    note: str = ""
    existing: Subscription | None = None

    @property
    def preselected(self) -> bool:
        """Ticked in the review list: new, with a price, not a guess, and not still a free trial."""
        c = self.candidate
        return (self.status == "new" and c.cost is not None and c.confidence != "low"
                and c.currency == "USD" and c.kind != "trial")


@dataclass
class ScanReview:
    emails_checked: int
    since: date
    suggestions: list[Suggestion]
    ai: CheckResult | None = None      # what the AI check removed (None = check switched off)


def _find_existing(subs: list[Subscription], name: str) -> Subscription | None:
    key = name.lower()
    service_key = find_service(name)
    for sub in subs:
        if sub.name_key == key or (service_key and find_service(sub.name) == service_key):
            return sub
    return None


def review(db: Session, user: User, messages: list[MailMessage], today: date, days: int = 30,
           checker: AiChecker | None = None) -> ScanReview:
    """With a checker, a local AI model first removes emails that are not about a
    subscription (slow: call this from a worker thread)."""
    ai = checker.check(messages) if checker else None
    subs = service.list_subscriptions(db, user)
    suggestions = []
    for candidate in scan(ai.kept if ai else messages, today, days):
        existing = _find_existing(subs, candidate.name)
        note = ""
        if candidate.kind == "cancelled":
            status = "cancelled"
            note = ("Cancelled. You can delete it from your list." if existing
                    else "A cancellation email: nothing to add.")
        elif existing:
            status = "tracked"
            if candidate.cost is not None and candidate.currency == "USD" and to_money(existing.cost) != candidate.cost:
                note = f"Your list says ${existing.cost:,.2f}; the latest email says ${candidate.cost:,.2f}."
            else:
                note = "Already in your list."
        else:
            status = "new"
            if candidate.kind == "trial":
                note = "Free trial: you will be charged when it ends."
            elif candidate.kind == "price_change":
                note = "Price change notice: check the new price."
            if candidate.currency != "USD" and candidate.cost is not None:
                note = (note + " " if note else "") + f"Amount is in {candidate.currency}."
        category = existing.category if existing else service.resolve_category(db, user, "", candidate.name)
        suggestions.append(Suggestion(candidate, status, category, note, existing))

    order = {"new": 0, "tracked": 1, "cancelled": 2}
    suggestions.sort(key=lambda s: order[s.status])      # scan() already sorted by confidence
    return ScanReview(emails_checked=len(messages), since=today - timedelta(days=days), suggestions=suggestions,
                      ai=ai)
