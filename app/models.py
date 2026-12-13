"""
Database tables, described as Python classes (SQLAlchemy ORM).

Each class is one table and each attribute is one column. SQLAlchemy turns
"user.subscriptions" into the right SQL query for us.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_cents(value) -> int:
    """Decimal("12.99") -> 1299, rounding half-up to the nearest cent."""
    return int((Decimal(value) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Stored in lowercase so "Alice" and "alice" are the same account
    username: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    # Optional monthly budget, stored in cents (see Subscription.cost_cents)
    monthly_budget_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    # Reminder settings. New columns get a server_default so they can be added to
    # an existing database (see db.add_missing_columns).
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    remind_email: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    remind_days: Mapped[int] = mapped_column(Integer, default=3, server_default="3")      # days before a payment
    remind_big: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")    # 30-day heads-up

    # Deleting a user also deletes their subscriptions and notifications
    subscriptions: Mapped[list[Subscription]] = relationship(
        back_populates="user", cascade="all, delete-orphan", order_by="Subscription.name"
    )
    notifications: Mapped[list[Notification]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    category_choices: Mapped[list[CategoryChoice]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )
    skipped_senders: Mapped[list[SkippedSender]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def monthly_budget(self) -> Decimal | None:
        if self.monthly_budget_cents is None:
            return None
        return (Decimal(self.monthly_budget_cents) / 100).quantize(Decimal("0.01"))

    @monthly_budget.setter
    def monthly_budget(self, value: Decimal | None) -> None:
        self.monthly_budget_cents = None if value is None else _to_cents(value)


class Subscription(Base):
    __tablename__ = "subscriptions"
    # One user cannot have two subscriptions with the same name (ignoring case)
    __table_args__ = (UniqueConstraint("user_id", "name_key", name="uq_user_subscription_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    name_key: Mapped[str] = mapped_column(String(60))      # lowercase copy of name, for uniqueness
    # Money is stored as whole cents (an integer) so no rounding errors can creep in;
    # the `cost` property below converts to and from Decimal dollars.
    cost_cents: Mapped[int] = mapped_column(Integer)
    billing_cycle: Mapped[str] = mapped_column(String(10))
    category: Mapped[str] = mapped_column(String(40))
    next_payment: Mapped[date] = mapped_column(Date)
    # Free trials: the day the trial ends and the first charge is made (None = not a trial)
    trial_ends: Mapped[date | None] = mapped_column(Date, nullable=True, default=None)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    user: Mapped[User] = relationship(back_populates="subscriptions")
    notifications: Mapped[list[Notification]] = relationship(
        back_populates="subscription", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def cost(self) -> Decimal:
        return (Decimal(self.cost_cents) / 100).quantize(Decimal("0.01"))

    @cost.setter
    def cost(self, value: Decimal) -> None:
        self.cost_cents = _to_cents(value)

    def on_trial(self, today: date) -> bool:
        """Still in its free trial (the first charge is today or later)."""
        return self.trial_ends is not None and today <= self.trial_ends

    def set_name(self, name: str) -> None:
        """Always use this to change the name, so name_key stays in sync."""
        self.name = name
        self.name_key = name.lower()


class Notification(Base):
    """One reminder about one upcoming payment ("Netflix renews tomorrow").

    Created at most once per subscription, payment date and kind, so running the
    reminder job again never repeats a reminder or an email."""

    __tablename__ = "notifications"
    __table_args__ = (UniqueConstraint("subscription_id", "due_date", "kind", name="uq_notification_once"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    subscription_id: Mapped[int] = mapped_column(ForeignKey("subscriptions.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))            # "soon" or "big" (yearly / quarterly heads-up)
    due_date: Mapped[date] = mapped_column(Date)
    amount_cents: Mapped[int] = mapped_column(Integer)       # the price when the reminder was made
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship(back_populates="notifications")
    subscription: Mapped[Subscription] = relationship(back_populates="notifications")

    @property
    def amount(self) -> Decimal:
        return (Decimal(self.amount_cents) / 100).quantize(Decimal("0.01"))

    @property
    def unread(self) -> bool:
        return self.read_at is None


class CategoryChoice(Base):
    """The category a user picked for a subscription name, so the same name gets
    the same category next time (for example after deleting and adding it again,
    or when it turns up in an email scan or a CSV file)."""

    __tablename__ = "category_choices"
    __table_args__ = (UniqueConstraint("user_id", "name_key", name="uq_category_choice"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name_key: Mapped[str] = mapped_column(String(60))       # lowercase subscription name
    category: Mapped[str] = mapped_column(String(40))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class SkippedSender(Base):
    """A sender domain ("lenscrafters.com") this user never wants email scans to look at."""

    __tablename__ = "skipped_senders"
    __table_args__ = (UniqueConstraint("user_id", "domain", name="uq_skipped_sender"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    domain: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ServiceLookup(Base):
    """What an online lookup said about a service name ("mubi" -> "video streaming
    service"), so each name is looked up at most once in a while. Shared by all
    users: it holds only the service name and a public description, never who asked."""

    __tablename__ = "service_lookups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name_key: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    description: Mapped[str | None] = mapped_column(String(250), nullable=True)   # None: nothing found
    looked_up_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
