"""Small public endpoints: is the server up, and which categories / cycles exist."""

from fastapi import APIRouter

from app import __version__
from app.core.billing import CYCLES
from app.core.categories import STANDARD_CATEGORIES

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
