"""
The six sample subscriptions from the original course project.
New users can start with them, and the tests use them as a known benchmark:
monthly total $93.24, annual total $1,118.88.
"""

from datetime import date
from decimal import Decimal

from app.core.types import SubscriptionData


def sample_subscriptions() -> list[SubscriptionData]:
    """Return fresh copies every time, so callers can change them safely."""
    return [
        SubscriptionData("StreamBox", Decimal("12.00"), "monthly", "Entertainment", date(2026, 12, 1)),
        SubscriptionData("CloudDrive Pro", Decimal("120.00"), "yearly", "Software", date(2026, 12, 8)),
        SubscriptionData("GymPass", Decimal("45.50"), "monthly", "Health", date(2026, 11, 29)),
        SubscriptionData("NewsWire", Decimal("6.00"), "monthly", "Entertainment", date(2026, 12, 15)),
        SubscriptionData("CodeVault", Decimal("18.75"), "monthly", "Software", date(2026, 12, 8)),
        SubscriptionData("MedApp", Decimal("0.99"), "monthly", "Health", date(2027, 1, 10)),
    ]
