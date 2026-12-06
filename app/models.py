"""
Database tables, described as Python classes (SQLAlchemy ORM).

Each class is one table and each attribute is one column. SQLAlchemy turns
"user.subscriptions" into the right SQL query for us.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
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

    # Deleting a user also deletes their subscriptions
    subscriptions: Mapped[list[Subscription]] = relationship(
        back_populates="user", cascade="all, delete-orphan", order_by="Subscription.name"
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
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    user: Mapped[User] = relationship(back_populates="subscriptions")

    @property
    def cost(self) -> Decimal:
        return (Decimal(self.cost_cents) / 100).quantize(Decimal("0.01"))

    @cost.setter
    def cost(self, value: Decimal) -> None:
        self.cost_cents = _to_cents(value)

    def set_name(self, name: str) -> None:
        """Always use this to change the name, so name_key stays in sync."""
        self.name = name
        self.name_key = name.lower()
