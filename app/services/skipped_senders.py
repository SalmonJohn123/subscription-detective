"""
Senders that email scans skip: a built-in list of banks, ticket sellers and the like
(they send "payment" and "receipt" emails but never subscriptions), plus the senders
each user ticked as "not a subscription" on a results page.

Skipped senders are left out of the Gmail search itself, so they do not use up any
of the scan's room, and their emails are never shown to the rules or the AI check.
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.email_scan import NOT_SUBSCRIPTION_DOMAINS, registered_domain
from app.models import SkippedSender, User

MAX_PER_USER = 200
_DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$")


def clean_domain(value: str) -> str | None:
    """"LensCrafters <hello@email.lenscrafters.com>", "lenscrafters.com" -> "lenscrafters.com"."""
    text = value.strip().lower()
    if "<" in text and ">" in text:
        text = text.split("<", 1)[1].split(">", 1)[0]
    text = text.split("@")[-1].strip().strip(".")
    if not text or len(text) > 100 or not _DOMAIN.match(text):
        return None
    return registered_domain("x@" + text)


def list_yours(db: Session, user: User) -> list[str]:
    rows = db.scalars(select(SkippedSender.domain).where(SkippedSender.user_id == user.id)
                      .order_by(SkippedSender.domain))
    return list(rows)


def skip_set(db: Session, user: User) -> frozenset[str]:
    """Every domain this user's scans skip (built-in + their own)."""
    return NOT_SUBSCRIPTION_DOMAINS | frozenset(list_yours(db, user))


def add(db: Session, user: User, values: list[str]) -> list[str]:
    """Add domains; returns the ones that were new. Invalid values are ignored."""
    existing = set(list_yours(db, user))
    added = []
    for value in values:
        domain = clean_domain(value)
        if not domain or domain in existing or domain in NOT_SUBSCRIPTION_DOMAINS:
            continue
        if len(existing) >= MAX_PER_USER:
            raise ValueError(f"You can skip at most {MAX_PER_USER} senders.")
        db.add(SkippedSender(user_id=user.id, domain=domain))
        existing.add(domain)
        added.append(domain)
    try:
        db.commit()
    except IntegrityError:          # the same domain added twice at the same moment
        db.rollback()
        return []
    return added


def remove(db: Session, user: User, domain: str) -> bool:
    row = db.scalar(select(SkippedSender).where(SkippedSender.user_id == user.id,
                                                SkippedSender.domain == domain.strip().lower()))
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
