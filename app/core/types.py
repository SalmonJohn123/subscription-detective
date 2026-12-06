"""
A lightweight description of a subscription, used outside the database
(sample data, tests, CSV and email importers).

The core functions only need these five attributes, so they work both with
SubscriptionData and with the database model in app/models.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol


class SubscriptionLike(Protocol):
    """Anything with these attributes can be passed to the core functions."""

    name: str
    cost: Decimal
    billing_cycle: str
    category: str
    next_payment: date


@dataclass
class SubscriptionData:
    name: str
    cost: Decimal
    billing_cycle: str
    category: str
    next_payment: date
