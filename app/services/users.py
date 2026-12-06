"""Creating accounts and signing in."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.validation import parse_budget
from app.models import User
from app.security import hash_password, verify_password

USERNAME_PATTERN = re.compile(r"^[a-z0-9_.-]{3,30}$")
MIN_PASSWORD_LENGTH = 8


class UsernameTakenError(ValueError):
    pass


def clean_username(text) -> str:
    """3-30 characters: letters, digits, dot, dash or underscore. Stored in lowercase."""
    username = str(text or "").strip().lower()
    if not USERNAME_PATTERN.match(username):
        raise ValueError("Username must be 3-30 characters: letters, digits, . - or _.")
    return username


def check_password_rules(password) -> str:
    password = str(password or "")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > 200:
        raise ValueError("Password is too long.")
    return password


def find_user(db: Session, username: str) -> User | None:
    return db.scalars(select(User).where(User.username == username.strip().lower())).first()


def create_user(db: Session, username: str, password: str) -> User:
    """Validate and create an account. Raises ValueError (or UsernameTakenError) with a user-facing message."""
    username = clean_username(username)
    password = check_password_rules(password)
    if find_user(db, username) is not None:
        raise UsernameTakenError("That username is already taken.")
    user = User(username=username, password_hash=hash_password(password))
    db.add(user)
    db.commit()
    return user


def authenticate(db: Session, username: str, password: str) -> User | None:
    """The user if the username and password match, otherwise None.
    The same message is shown for "no such user" and "wrong password", so the
    login form does not reveal which usernames exist."""
    user = find_user(db, str(username or ""))
    if user is None:
        # Still run a hash so the response time does not reveal whether the user exists
        verify_password(str(password or ""), _DUMMY_HASH)
        return None
    if not verify_password(str(password or ""), user.password_hash):
        return None
    return user


_DUMMY_HASH = hash_password("not-a-real-password")


def set_budget(db: Session, user: User, raw) -> None:
    """Set (or clear, with an empty value) the user's monthly budget. Raises ValueError."""
    user.monthly_budget = parse_budget(raw)
    db.commit()
