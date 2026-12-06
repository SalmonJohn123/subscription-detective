"""
Account endpoints. Signing in stores the user's id in a signed session
cookie, which the browser (or the /docs page) then sends with every request.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.api.schemas import Credentials, UserOut
from app.db import get_db
from app.deps import require_api_user
from app.models import User
from app.services.users import UsernameTakenError, authenticate, create_user

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _sign_in(request: Request, user: User) -> None:
    request.session.clear()               # start a fresh session on every sign-in
    request.session["user_id"] = user.id


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=UserOut)
def register(body: Credentials, request: Request, db: Session = Depends(get_db)):
    """Create an account and sign in."""
    try:
        user = create_user(db, body.username, body.password)
    except UsernameTakenError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    _sign_in(request, user)
    return UserOut(id=user.id, username=user.username)


@router.post("/login", response_model=UserOut)
def login(body: Credentials, request: Request, db: Session = Depends(get_db)):
    """Sign in with a username and password."""
    user = authenticate(db, body.username, body.password)
    if user is None:
        raise HTTPException(status_code=401, detail="Wrong username or password.")
    _sign_in(request, user)
    return UserOut(id=user.id, username=user.username)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request):
    """Sign out."""
    request.session.clear()


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(require_api_user)):
    """Who is signed in."""
    return UserOut(id=user.id, username=user.username)
