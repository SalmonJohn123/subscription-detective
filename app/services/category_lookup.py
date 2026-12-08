"""
Suggest a category for a subscription name. The first answer found wins:

1. "yours"  - the category this user picked for this name before
2. "known"  - the built-in list of well-known services (app/core/categories.py)
3. "online" - a one-line description from Wikidata ("video streaming service"),
              turned into a category by the same keyword rules as everything else

Only the service name is sent to Wikidata (no price, account or other detail),
answers are kept in the service_lookups table so each name is looked up at most
once in a while, and a slow or missing network simply means "no suggestion".
The suggestion is only a suggestion: the user can always change the category.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import __version__
from app.core.categories import category_from_description, service_candidates
from app.models import CategoryChoice, ServiceLookup, User

WIKIDATA_URL = "https://www.wikidata.org/w/api.php"
TIMEOUT_SECONDS = 3          # never keep the user waiting longer than this
CACHE_DAYS = 90              # look a name up again after this long
MIN_LENGTH = 3               # "Mu" is too short to look up
USER_AGENT = f"SubscriptionDetective/{__version__} (category suggestions)"

# A lookup takes a service name and returns a description, or None if nothing was found.
# It raises LookupFailed when the answer is unknown (no network, too slow, too many lookups).
Lookup = Callable[[str], "str | None"]


class LookupFailed(Exception):
    pass


# ============================================================
# Wikidata
# ============================================================
def _http_get_json(url: str, timeout: float) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


HTTP = _http_get_json        # tests replace this with a fake


def _has_cjk(text: str) -> bool:
    return any("㐀" <= ch <= "鿿" for ch in text)


def _queries(name: str) -> list[str]:
    """The full name first; then the first word ("Mubi Premium" -> "Mubi")."""
    queries = [name]
    first = name.split()[0]
    if first != name and len(first) >= MIN_LENGTH:
        queries.append(first)
    return queries


def wikidata_description(name: str, timeout: float = TIMEOUT_SECONDS) -> str | None:
    """English description of the best Wikidata match for a name, e.g.
    "Mubi" -> "video streaming service", "爱奇艺" -> "Chinese video streaming service".
    Only the top match is used: a less likely match is more often something else."""
    language = "zh" if _has_cjk(name) else "en"
    try:
        for query in _queries(name):
            url = WIKIDATA_URL + "?" + urllib.parse.urlencode({
                "action": "wbsearchentities", "format": "json", "type": "item", "limit": 1,
                "language": language, "uselang": "en", "search": query,
            })
            results = HTTP(url, timeout).get("search") or []
            if results:
                description = str(results[0].get("description") or "").strip()
                return description[:250] or None
    except (urllib.error.URLError, OSError, TimeoutError, ValueError, AttributeError) as error:
        raise LookupFailed(str(error)) from None
    return None


def limited(lookup: Lookup, allow: Callable[[], bool]) -> Lookup:
    """The same lookup, but refusing (LookupFailed) when allow() says there were too many."""
    def wrapper(name: str) -> str | None:
        if not allow():
            raise LookupFailed("Too many lookups for now.")
        return lookup(name)
    return wrapper


# ============================================================
# Remembering the user's own choices
# ============================================================
def _key(name: str) -> str:
    return " ".join(str(name or "").split()).lower()[:60]


def remembered_category(db: Session, user: User, name: str) -> str | None:
    return db.scalars(select(CategoryChoice.category).where(
        CategoryChoice.user_id == user.id, CategoryChoice.name_key == _key(name))).first()


def remember_category(db: Session, user: User, name: str, category: str) -> None:
    """Remember (or update) the user's category for this name. The caller commits."""
    key = _key(name)
    if not key or not category or category == "Other":      # "Other" says nothing worth reusing
        return
    choice = db.scalars(select(CategoryChoice).where(
        CategoryChoice.user_id == user.id, CategoryChoice.name_key == key)).first()
    if choice is None:
        db.add(CategoryChoice(user_id=user.id, name_key=key, category=category))
    elif choice.category != category:
        choice.category = category


# ============================================================
# Looking a name up online (with a cache)
# ============================================================
def _fresh(row: ServiceLookup, now: datetime) -> bool:
    looked_up_at = row.looked_up_at
    if looked_up_at.tzinfo is None:                  # SQLite gives back dates without a time zone
        looked_up_at = looked_up_at.replace(tzinfo=timezone.utc)
    return now - looked_up_at < timedelta(days=CACHE_DAYS)


def description_for(db: Session, name: str, lookup: Lookup | None) -> str | None:
    """A description of the service, from the cache or (with a lookup) from the internet.

    Saving a new answer commits, so call this only when nothing else is waiting to be saved."""
    key = _key(name)
    if len(key) < MIN_LENGTH:
        return None
    now = datetime.now(timezone.utc)
    row = db.scalars(select(ServiceLookup).where(ServiceLookup.name_key == key)).first()
    if row is not None and (lookup is None or _fresh(row, now)):
        return row.description
    if lookup is None:
        return None
    try:
        description = lookup(name)
    except LookupFailed:
        return row.description if row is not None else None      # try again another time
    if row is None:
        db.add(ServiceLookup(name_key=key, description=description, looked_up_at=now))
    else:
        row.description, row.looked_up_at = description, now
    try:
        db.commit()
    except IntegrityError:                           # someone else saved the same name just now
        db.rollback()
    return description


# ============================================================
# Putting it together
# ============================================================
@dataclass
class CategorySuggestion:
    category: str | None = None
    source: str | None = None                        # "yours", "known" or "online"
    description: str | None = None                   # what Wikidata said (source "online")
    candidates: list[tuple[str, str]] = field(default_factory=list)   # "Amazon" -> several


def suggest_category(db: Session, user: User | None, name: str, *, lookup: Lookup | None = None) -> CategorySuggestion:
    """The most likely category for a subscription name (see the top of this file).
    Without a lookup, earlier online answers are still used, but nothing new is fetched."""
    name = " ".join(str(name or "").split())
    if not name:
        return CategorySuggestion()
    if user is not None:
        mine = remembered_category(db, user, name)
        if mine:
            return CategorySuggestion(mine, "yours")
    candidates = service_candidates(name)
    categories = {category for _, category in candidates}
    if len(categories) == 1:
        return CategorySuggestion(categories.pop(), "known", candidates=candidates)
    if candidates:                                   # "Amazon": music, shopping or video?
        return CategorySuggestion(candidates=candidates)
    description = description_for(db, name, lookup)
    category = category_from_description(description)
    if category:
        return CategorySuggestion(category, "online", description)
    return CategorySuggestion(description=description)
