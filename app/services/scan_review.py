"""
Turn scan results into suggestions for one user: which ones are new, which are
already in their list (maybe at a different price), and which were cancelled.
Nothing is added here: the user picks what to add.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.core.billing import to_money
from app.core.email_scan import Candidate, MailMessage, registered_domain, scan
from app.core.service_links import find_service
from app.models import Subscription, User
from app.services import subscriptions as service
from app.services.ai_check import AiChecker, CheckResult, EarlyAnswers
from app.services.gmail_api import SearchStats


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
class EmailOutcome:
    """What happened to one email, for the "all emails checked" list on the results page."""
    message: MailMessage
    result: str                  # "suggested", "ai_removed", "not_recognized" or "skipped_sender"
    detail: str = ""             # the subscription it went into, or the AI's reason

    @property
    def domain(self) -> str:
        return registered_domain(self.message.sender_email)


@dataclass
class ScanReview:
    emails_checked: int
    since: date
    suggestions: list[Suggestion]
    ai: CheckResult | None = None      # what the AI check removed (None = check switched off)
    emails: list[EmailOutcome] = field(default_factory=list)   # every email checked, newest first
    search: SearchStats | None = None    # what the Gmail search did (Gmail sign-in only)

    @property
    def recognized(self) -> int:
        """Emails the rules saw as a receipt, renewal, trial, price change or cancellation."""
        return sum(1 for o in self.emails if o.result in ("suggested", "ai_removed"))

    @property
    def skipped(self) -> int:
        return sum(1 for o in self.emails if o.result == "skipped_sender")

    @property
    def ai_removed(self) -> int:
        return len(self.ai.rejected) if self.ai else 0


def _find_existing(subs: list[Subscription], name: str) -> Subscription | None:
    key = name.lower()
    service_key = find_service(name)
    for sub in subs:
        if sub.name_key == key or (service_key and find_service(sub.name) == service_key):
            return sub
    return None


def review(db: Session, user: User, messages: list[MailMessage], today: date, days: int = 30,
           checker: AiChecker | None = None, search: SearchStats | None = None,
           skip: frozenset[str] = frozenset(), progress: SearchStats | None = None,
           early: EarlyAnswers | None = None) -> ScanReview:
    """Emails from skipped senders are set aside first. With a checker, a local AI model
    then removes emails that are not about a subscription (slow: call this from a worker thread).
    `early`: questions the checker already started asking while the emails were downloading."""
    skipped = [m for m in messages if registered_domain(m.sender_email) in skip]
    kept = [m for m in messages if registered_domain(m.sender_email) not in skip]
    ai = checker.check(kept, progress, early) if checker else None
    subs = service.list_subscriptions(db, user)
    suggestions = []
    for candidate in scan(ai.kept if ai else kept, today, days, ai.rescued if ai else None):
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
                      ai=ai, emails=_outcomes(messages, suggestions, ai, {id(m) for m in skipped}), search=search)


def _outcomes(messages: list[MailMessage], suggestions: list[Suggestion], ai: CheckResult | None,
              skipped: set[int]) -> list[EmailOutcome]:
    used = {id(m): s.candidate.name for s in suggestions for m in s.candidate.emails}
    removed = {id(r.message): r.reason for r in (ai.rejected if ai else [])}
    outcomes = []
    for m in messages:
        if id(m) in skipped:
            outcomes.append(EmailOutcome(m, "skipped_sender", registered_domain(m.sender_email)))
        elif id(m) in used:
            outcomes.append(EmailOutcome(m, "suggested", used[id(m)]))
        elif id(m) in removed:
            outcomes.append(EmailOutcome(m, "ai_removed", removed[id(m)]))
        else:
            outcomes.append(EmailOutcome(m, "not_recognized"))
    outcomes.sort(key=lambda o: o.message.date, reverse=True)
    return outcomes
