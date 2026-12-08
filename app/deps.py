"""
FastAPI "dependencies": small functions that endpoints declare as parameters,
for example `user: User = Depends(require_api_user)`. FastAPI runs them first
and passes in the result, so login checks are written once, not in every endpoint.
"""

from __future__ import annotations

from datetime import date
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.services.category_lookup import Lookup, limited


class LoginRequired(Exception):
    """Raised by web pages when nobody is signed in; turned into a redirect to /login."""

    def __init__(self, next_path: str = "/"):
        self.next_path = next_path


def current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    """The signed-in user, or None. The session cookie only stores the user's id."""
    user_id = request.session.get("user_id")
    if user_id is None:
        return None
    user = db.get(User, user_id)
    if user is None:                       # account was deleted: forget the stale session
        request.session.pop("user_id", None)
    return user


def require_api_user(user: User | None = Depends(current_user)) -> User:
    """For JSON endpoints: 401 Unauthorized if not signed in."""
    if user is None:
        raise HTTPException(status_code=401, detail="Not signed in.")
    return user


def require_web_user(request: Request, user: User | None = Depends(current_user)) -> User:
    """For HTML pages: send the visitor to the login page, then back here afterwards."""
    if user is None:
        raise LoginRequired(next_path=request.url.path)
    return user


def category_lookup(request: Request, user: User | None = Depends(current_user)) -> Lookup | None:
    """The online category lookup for a signed-in user (None when it is switched off),
    limited to a few lookups per user every few minutes."""
    lookup = request.app.state.category_lookup
    if lookup is None or user is None:
        return None
    throttle = request.app.state.lookup_throttle
    return limited(lookup, lambda: throttle.allow(user.id))


def get_today(request: Request) -> date:
    """Today's date. Tests replace app.state.today to pretend it is another day."""
    return request.app.state.today()


def login_redirect_url(next_path: str) -> str:
    return f"/login?next={quote(next_path)}"


def safe_next(next_path: str | None) -> str:
    """Only allow redirects to paths on this site ("/subscriptions"), never to
    other websites ("https://evil.example" or "//evil.example")."""
    if next_path and next_path.startswith("/") and not next_path.startswith("//"):
        return next_path
    return "/"
