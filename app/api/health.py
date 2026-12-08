"""Small public endpoints: is the server up, and which categories / cycles exist."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import __version__
from app.core.billing import CYCLES
from app.core.categories import STANDARD_CATEGORIES
from app.db import get_db
from app.deps import category_lookup, current_user
from app.models import User
from app.services.category_lookup import Lookup
from app.services.category_lookup import suggest_category as suggest

router = APIRouter(prefix="/api", tags=["meta"])


@router.get("/health")
def health() -> dict:
    """Returns {"status": "ok"} while the server is running."""
    return {"status": "ok", "version": __version__}


@router.get("/meta")
def meta() -> dict:
    """Lists the supported billing cycles and the standard categories."""
    return {
        "billing_cycles": list(CYCLES),
        "categories": [{"name": name, "description": desc} for name, desc in STANDARD_CATEGORIES],
    }


@router.get("/categories/suggest")
def suggest_category(name: str = "", online: bool = False, user: User | None = Depends(current_user),
                     db: Session = Depends(get_db), lookup: Lookup | None = Depends(category_lookup)) -> dict:
    """Which category a subscription name probably belongs to.

    "Netflix" -> suggested "Entertainment" (source "known"); "Amazon" -> several candidates,
    no single suggestion. When signed in, your own earlier choice comes first (source "yours"),
    and with online=true an unknown name is looked up on Wikidata (source "online";
    only the name is sent, at most a few lookups every few minutes)."""
    result = suggest(db, user, name[:60], lookup=lookup if online else None)
    return {
        "suggested": result.category,
        "source": result.source,
        "description": result.description,
        "candidates": [{"service": service.title(), "category": category}
                       for service, category in result.candidates],
    }
