"""Sign-up, sign-in and sign-out pages."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import current_user, safe_next
from app.models import User
from app.security import read_form
from app.services.users import authenticate, create_user
from app.web.templating import flash, render

router = APIRouter(include_in_schema=False)


def _sign_in(request: Request, user: User) -> None:
    request.session.clear()               # fresh session (also gets a new CSRF token)
    request.session["user_id"] = user.id


@router.get("/register", response_class=HTMLResponse)
def register_form(request: Request, user: User | None = Depends(current_user)):
    if user is not None:
        return RedirectResponse("/", status_code=303)
    return render(request, "register.html", {"username": "", "error": None})


@router.post("/register", response_class=HTMLResponse)
async def register(request: Request, db: Session = Depends(get_db)):
    form = await read_form(request)
    try:
        if form.get("password") != form.get("confirm_password"):
            raise ValueError("The two passwords do not match.")
        user = create_user(db, form.get("username", ""), form.get("password", ""))
    except ValueError as error:
        return render(request, "register.html", {"username": form.get("username", ""), "error": str(error)},
                      status_code=400)
    _sign_in(request, user)
    flash(request, f"Welcome, {user.username}! Add your first subscription, or load the sample data to explore.")
    return RedirectResponse("/", status_code=303)


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request, next: str = "/", user: User | None = Depends(current_user)):
    if user is not None:
        return RedirectResponse(safe_next(next), status_code=303)
    return render(request, "login.html", {"username": "", "next": safe_next(next), "error": None})


@router.post("/login", response_class=HTMLResponse)
async def login(request: Request, db: Session = Depends(get_db)):
    form = await read_form(request)
    next_path = safe_next(form.get("next"))
    user = authenticate(db, form.get("username", ""), form.get("password", ""))
    if user is None:
        return render(request, "login.html",
                      {"username": form.get("username", ""), "next": next_path,
                       "error": "Wrong username or password."},
                      status_code=400)
    _sign_in(request, user)
    return RedirectResponse(next_path, status_code=303)


@router.post("/logout")
async def logout(request: Request):
    await read_form(request)
    request.session.clear()
    flash(request, "You have been signed out.")
    return RedirectResponse("/", status_code=303)
