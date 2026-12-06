"""
Security helpers: password hashing and CSRF tokens.

Passwords are never stored. We store a *hash*: a one-way scramble that can be
checked against a password but not turned back into it. scrypt is designed to
be slow and memory-hungry, which makes guessing passwords expensive for an
attacker who steals the database. Each password gets its own random "salt",
so two users with the same password still get different hashes.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from fastapi import HTTPException, Request
from starlette.datastructures import FormData

# scrypt cost parameters (n = CPU/memory cost, r = block size, p = parallelism)
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(password: str) -> str:
    """Return a string like "scrypt$16384$8$1$<salt>$<hash>" that is safe to store."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    """True if password matches the stored hash."""
    try:
        algorithm, n, r, p, salt_b64, digest_b64 = stored.split("$")
        if algorithm != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p))
    except (ValueError, TypeError):
        return False
    # compare_digest takes the same time whether the first or last byte differs,
    # so an attacker cannot learn anything from how long the check takes
    return hmac.compare_digest(actual, expected)


# ============================================================
# CSRF protection for HTML forms
#
# Without this, another website could contain a hidden form that posts to
# our app; the browser would send the user's login cookie along with it.
# Every form we render carries a secret token stored in the user's session,
# and every form we accept must send that same token back.
# ============================================================
def csrf_token(request: Request) -> str:
    """The current session's CSRF token (created on first use)."""
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


async def read_form_data(request: Request) -> FormData:
    """Read a submitted HTML form (including file uploads) and reject it unless its CSRF token is valid."""
    form = await request.form()
    sent = form.get("csrf_token", "")
    expected = request.session.get("csrf", "")
    if not isinstance(sent, str) or not expected or not hmac.compare_digest(sent, expected):
        raise HTTPException(status_code=400, detail="Your form expired. Please go back, reload the page and try again.")
    return form


async def read_form(request: Request) -> dict[str, str]:
    """Like read_form_data, for forms with text fields only: returns {name: value}."""
    form = await read_form_data(request)
    return {key: str(value) for key, value in form.items() if key != "csrf_token"}
