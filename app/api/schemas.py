"""
Shapes of the JSON sent to and returned by the API (Pydantic models).

FastAPI uses these to read request bodies and to draw the forms on /docs.
Input fields accept loose types (a cost may be "12.99" or 12.99); the real
checks happen in app/services/subscriptions.validate_fields, the same code
the web forms use.

Money is returned as strings like "12.99" so no precision is lost.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field

from app.core.billing import annual_cost, monthly_cost, to_money
from app.models import Subscription


class Credentials(BaseModel):
    username: str = Field(examples=["alice"])
    password: str = Field(examples=["correct horse battery"])


class UserOut(BaseModel):
    id: int
    username: str


class SubscriptionCreate(BaseModel):
    name: str = Field(examples=["Netflix"])
    cost: str | float = Field(examples=["15.49"])
    billing_cycle: str = Field(examples=["monthly"], description="weekly, monthly, quarterly or yearly")
    category: str | None = Field(default=None, examples=["Entertainment"],
                                 description="Leave empty to detect it from the name")
    next_payment: str = Field(examples=["2026-12-15"], description="YYYY-MM-DD")
    trial: bool = Field(False, description="A free trial: next_payment is the day it ends and the first charge")
    notes: str | None = None


class SubscriptionUpdate(BaseModel):
    """Send only the fields you want to change."""
    name: str | None = None
    cost: str | float | None = None
    billing_cycle: str | None = None
    category: str | None = None
    next_payment: str | None = None
    trial: bool | None = None
    notes: str | None = None


class SubscriptionOut(BaseModel):
    id: int
    name: str
    cost: Decimal
    billing_cycle: str
    category: str
    next_payment: date
    trial_ends: date | None = Field(description="Free trial: the day it ends and the first charge (null if not a trial)")
    notes: str | None
    monthly_cost: Decimal
    annual_cost: Decimal

    @classmethod
    def from_model(cls, sub: Subscription) -> SubscriptionOut:
        return cls(
            id=sub.id, name=sub.name, cost=to_money(sub.cost), billing_cycle=sub.billing_cycle,
            category=sub.category, next_payment=sub.next_payment, trial_ends=sub.trial_ends, notes=sub.notes,
            monthly_cost=to_money(monthly_cost(sub.cost, sub.billing_cycle)),
            annual_cost=to_money(annual_cost(sub.cost, sub.billing_cycle)),
        )


class PaymentOut(BaseModel):
    date: date
    subscription_id: int
    name: str
    amount: Decimal


class SummaryOut(BaseModel):
    count: int
    total_monthly: Decimal
    total_annual: Decimal
    by_category: dict[str, Decimal]
    upcoming: list[PaymentOut]


class BudgetIn(BaseModel):
    monthly_budget: str | float | None = Field(examples=["100.00"], description="null removes the budget")


class BudgetStatusOut(BaseModel):
    budget: Decimal
    spent: Decimal
    remaining: Decimal
    percent: int
    level: str = Field(description="ok (< 80%), warning (80-100%) or over (> 100%)")


class BudgetOut(BaseModel):
    monthly_budget: Decimal | None
    status: BudgetStatusOut | None


class ReminderOut(BaseModel):
    date: date
    days_left: int
    kind: str = Field(description="soon (within your reminder days), big (yearly / quarterly renewal within 30 days) "
                                  "or trial (a free trial ends and the first charge is made)")
    subscription_id: int
    name: str
    amount: Decimal


class CalendarDayOut(BaseModel):
    date: date
    total: Decimal
    payments: list[PaymentOut]


class CalendarOut(BaseModel):
    month: str
    total: Decimal
    days: list[CalendarDayOut]


class CashFlowMonthOut(BaseModel):
    month: str
    amount: Decimal


class ImportRowOut(BaseModel):
    line: int
    status: str = Field(description="new, update, skip (name exists, mode=skip) or error")
    name: str
    category: str
    errors: dict[str, str]


class ImportReportOut(BaseModel):
    applied: bool = Field(description="false for a dry run: nothing was changed")
    counts: dict[str, int]
    ignored_columns: list[str]
    rows: list[ImportRowOut]


class GoogleStatusOut(BaseModel):
    ready: bool = Field(description="Sign in with Google is set up on this server")
    redirect_uri: str = Field(description="The address Google must be allowed to send people back to")


class GoogleStartOut(BaseModel):
    auth_url: str = Field(description="Open this in a sign-in sheet (ASWebAuthenticationSession)")
    callback_scheme: str = Field(description="After Google, the sheet is sent to <scheme>://gmail?state=...; "
                                             "then follow the scan with GET /api/scan/status")


class EmailEvidenceOut(BaseModel):
    date: date
    sender: str
    subject: str
    message_id: str = Field("", description="The email's Message-ID header (without < >)")
    link: str | None = Field(None, description="Opens this email in webmail (Gmail), when known")
    mail_app_link: str | None = Field(None, description="message: link that opens this email in Apple Mail")


class ScanSuggestionOut(BaseModel):
    name: str
    status: str = Field(description="new, tracked (already in your list) or cancelled")
    cost: Decimal | None
    currency: str
    billing_cycle: str
    cycle_guessed: bool
    next_payment: date
    next_payment_estimated: bool
    category: str
    kind: str = Field(description="receipt, upcoming, started, trial, price_change or cancelled (latest email)")
    confidence: str
    note: str
    emails: list[EmailEvidenceOut]


class SkippedSendersOut(BaseModel):
    yours: list[str] = Field(description="senders you chose to skip")
    built_in: list[str] = Field(description="always skipped: banks, ticket sellers, airlines and others")


class SkippedSendersIn(BaseModel):
    domains: list[str] = Field(max_length=200, description='domains or addresses, e.g. "lenscrafters.com"')


class AiRejectedOut(BaseModel):
    date: date
    sender: str
    subject: str
    kind: str = Field(description="what the model thinks the email is, e.g. promotion or one_time_purchase")
    reason: str


class AiCheckOut(BaseModel):
    model: str
    checked: int = Field(description="emails the model answered (similar emails are asked about once)")
    skipped: str = Field(description="why the check did not run or stopped early; empty when it finished")
    rejected: list[AiRejectedOut] = Field(description="emails removed because they are not about a subscription")


class ScanOut(BaseModel):
    emails_checked: int
    since: date
    suggestions: list[ScanSuggestionOut]
    ai_check: AiCheckOut | None = Field(None, description="null when the AI check is switched off")


class ScanStatusOut(BaseModel):
    state: str = Field(description="none (no scan), running, done or failed")
    stage: str = Field("", description="what a running scan is doing now")
    done: int = 0
    total: int = Field(0, description="0 when the stage has no count")
    seconds: int = Field(0, description="how long the scan has been running")
    error: str = Field("", description="why it failed")
    result: ScanOut | None = Field(None, description="the suggestions, once done")


class NotificationOut(BaseModel):
    id: int
    kind: str = Field(description="soon (N days before) or big (30-day heads-up for a yearly / quarterly renewal)")
    subscription_id: int
    name: str
    due_date: date
    days_left: int
    amount: Decimal
    unread: bool
    emailed: bool


class NotificationListOut(BaseModel):
    unread: int
    notifications: list[NotificationOut]


class MarkReadIn(BaseModel):
    ids: list[int] | None = Field(default=None, description="Leave out to mark all as read")


class ReminderSettings(BaseModel):
    email: str | None = Field(default=None, description="Where reminder emails go (empty = none)")
    remind_email: bool = Field(default=False, description="Email reminders as well as showing them in the app")
    remind_days: int = Field(default=3, description="Days before each payment: 1, 3 or 7")
    remind_big: bool = Field(default=True, description="30-day heads-up before yearly / quarterly renewals")
