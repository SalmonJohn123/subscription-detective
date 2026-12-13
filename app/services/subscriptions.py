"""Adding, changing and removing a user's subscriptions."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.billing import roll_forward
from app.core.categories import normalize_category
from app.core.samples import sample_subscriptions
from app.core.validation import clean_category, clean_name, parse_cost, parse_cycle, parse_date
from app.models import Subscription, User
from app.services.category_lookup import Lookup, remember_category, suggest_category

MAX_NOTES_LENGTH = 500

# field name -> function that cleans the value or raises ValueError
_VALIDATORS = {
    "name": clean_name,
    "cost": parse_cost,
    "billing_cycle": parse_cycle,
    "category": clean_category,
    "next_payment": parse_date,
}


class DuplicateNameError(ValueError):
    pass


def is_ticked(value) -> bool:
    """A checkbox or true/false value from a form, the API or a CSV file."""
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def validate_fields(raw: dict, *, partial: bool = False) -> tuple[dict, dict]:
    """Check user input. Returns (clean values, {field: error message}).

    partial=True is for updates: fields that are missing are left unchanged.
    An empty category is allowed: it is filled in from the name later.
    """
    clean: dict = {}
    errors: dict[str, str] = {}
    for field, validator in _VALIDATORS.items():
        if field not in raw or raw[field] is None:
            if not partial and field != "category":
                errors[field] = "This field is required."
            continue
        if field == "category" and str(raw[field]).strip() == "":
            if not partial:
                clean["category"] = ""
            continue
        try:
            clean[field] = validator(raw[field])
        except ValueError as error:
            errors[field] = str(error)

    # "trial": the next payment is the first charge after a free trial
    if raw.get("trial") is not None:
        clean["trial"] = is_ticked(raw["trial"])

    if raw.get("notes") is not None:
        notes = str(raw["notes"]).strip()
        if len(notes) > MAX_NOTES_LENGTH:
            errors["notes"] = f"Notes must be at most {MAX_NOTES_LENGTH} characters."
        else:
            clean["notes"] = notes or None
    return clean, errors


def list_subscriptions(db: Session, user: User) -> list[Subscription]:
    return list(db.scalars(select(Subscription).where(Subscription.user_id == user.id).order_by(Subscription.name_key)))


def get_subscription(db: Session, user: User, subscription_id: int) -> Subscription | None:
    """A subscription only if it belongs to this user (others' ids act as "not found")."""
    return db.scalars(
        select(Subscription).where(Subscription.id == subscription_id, Subscription.user_id == user.id)
    ).first()


def _name_taken(db: Session, user: User, name: str, ignore_id: int | None = None) -> bool:
    query = select(Subscription.id).where(Subscription.user_id == user.id, Subscription.name_key == name.lower())
    if ignore_id is not None:
        query = query.where(Subscription.id != ignore_id)
    return db.scalars(query).first() is not None


def resolve_category(db: Session, user: User, category: str, name: str, *, lookup: Lookup | None = None) -> str:
    """Empty -> detect from the name: the user's earlier choice, a well-known service
    ("Netflix" -> Entertainment) or, with a lookup, an online description; else "Other".
    Otherwise -> a consistent spelling ("video games" -> Gaming, "music" -> Music)."""
    if not category:
        return suggest_category(db, user, name, lookup=lookup).category or "Other"
    existing = {s.category for s in list_subscriptions(db, user)}
    return normalize_category(category, existing)


def create_subscription(db: Session, user: User, clean: dict, *, lookup: Lookup | None = None) -> Subscription:
    """Add a subscription from already-validated values (see validate_fields).
    With an empty category, `lookup` may look the name up online (see category_lookup)."""
    if _name_taken(db, user, clean["name"]):
        raise DuplicateNameError(f"You already have a subscription called {clean['name']}.")
    category = resolve_category(db, user, clean.get("category", ""), clean["name"], lookup=lookup)
    sub = Subscription(
        user=user,
        cost=clean["cost"],
        billing_cycle=clean["billing_cycle"],
        category=category,
        next_payment=clean["next_payment"],
        trial_ends=clean["next_payment"] if clean.get("trial") else None,
        notes=clean.get("notes"),
    )
    sub.set_name(clean["name"])
    db.add(sub)
    if clean.get("category"):            # picked by the user: use it again for this name
        remember_category(db, user, sub.name, sub.category)
    db.commit()
    return sub


def update_subscription(db: Session, user: User, sub: Subscription, clean: dict) -> Subscription:
    """Apply validated changes. Fields not in `clean` stay as they are."""
    if "name" in clean:
        if _name_taken(db, user, clean["name"], ignore_id=sub.id):
            raise DuplicateNameError(f"You already have a subscription called {clean['name']}.")
        sub.set_name(clean["name"])
    if "cost" in clean:
        sub.cost = clean["cost"]
    if "billing_cycle" in clean:
        sub.billing_cycle = clean["billing_cycle"]
    if "category" in clean:
        new_category = resolve_category(db, user, clean["category"], sub.name)
        if clean["category"] and new_category != sub.category:   # the user changed it: remember
            remember_category(db, user, sub.name, new_category)
        sub.category = new_category
    if "next_payment" in clean:
        if sub.trial_ends is not None:       # the trial still ends on the (new) first payment
            sub.trial_ends = clean["next_payment"]
        sub.next_payment = clean["next_payment"]
    if "trial" in clean:
        sub.trial_ends = sub.next_payment if clean["trial"] else None
    if "notes" in clean:
        sub.notes = clean["notes"]
    db.commit()
    return sub


def delete_subscription(db: Session, sub: Subscription) -> None:
    db.delete(sub)
    db.commit()


def add_sample_subscriptions(db: Session, user: User) -> int:
    """Add the six sample subscriptions (skipping names the user already has). Returns how many were added."""
    added = 0
    for sample in sample_subscriptions():
        if _name_taken(db, user, sample.name):
            continue
        create_subscription(db, user, {
            "name": sample.name, "cost": sample.cost, "billing_cycle": sample.billing_cycle,
            "category": sample.category, "next_payment": sample.next_payment,
        })
        added += 1
    return added


def effective_next_payment(sub: Subscription, today: date) -> date:
    """The next payment on or after today (a stored date in the past has already been paid)."""
    return roll_forward(sub.next_payment, sub.billing_cycle, today)[0]
