"""Email scan pages: choose how to scan -> review suggestions -> add the ones you pick."""

from __future__ import annotations

import secrets
from datetime import date, timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from app.api.scan import THROTTLED, read_email_files, scan_mailbox
from app.core.billing import CYCLES
from app.core.email_scan import messages_from_files
from app.db import get_db
from app.deps import get_today, require_web_user
from app.models import User
from app.security import read_form, read_form_data
from app.services import gmail_api
from app.services import subscriptions as service
from app.services.mailbox import PROVIDERS, MailboxError
from app.services.scan_review import ScanReview, review
from app.web.templating import flash, render

router = APIRouter(prefix="/scan", include_in_schema=False)

DAY_CHOICES = (7, 30, 60, 90)
GOOGLE_NOT_SET_UP = ("Sign in with Google is not set up. Put the OAuth client file from Google Cloud in "
                     "instance/google_client.json (see the README).")


def _days(value) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError):
        return 30
    return days if days in DAY_CHOICES else 30


def _google_client(request) -> gmail_api.GoogleClient | None:
    return gmail_api.load_client(request.app.state.settings.google_client_file)


def _scan_page(request, user, *, error=None, provider="gmail", email="", days=30, status_code=200):
    # The password field is always rendered empty: it is never sent back to the browser
    return render(request, "scan.html", {
        "providers": PROVIDERS, "provider": provider, "email": email, "days": days,
        "day_choices": DAY_CHOICES, "error": error, "google_ready": _google_client(request) is not None,
    }, user=user, status_code=status_code)


def _results_page(request, user, result: ScanReview, source: str):
    return render(request, "scan_results.html", {"result": result, "source": source, "cycles": CYCLES},
                  user=user)


@router.get("", response_class=HTMLResponse)
def scan_page(request: Request, user: User = Depends(require_web_user)):
    return _scan_page(request, user)


@router.post("/mailbox", response_class=HTMLResponse)
async def scan_mailbox_page(request: Request, user: User = Depends(require_web_user),
                            db: Session = Depends(get_db), today: date = Depends(get_today)):
    form = await read_form(request)
    provider = form.get("provider") if form.get("provider") in PROVIDERS else "gmail"
    address, days = form.get("email", "").strip(), _days(form.get("days"))
    try:
        # Talking to the mail server is slow, blocking work: run it in a worker thread
        result = await run_in_threadpool(scan_mailbox, request, db, user, provider, address,
                                         form.get("app_password", ""), days, today)
    except (MailboxError, PermissionError) as error:
        return _scan_page(request, user, error=str(error), provider=provider, email=address, days=days,
                          status_code=429 if isinstance(error, PermissionError) else 400)
    return _results_page(request, user, result, PROVIDERS[provider].name)


@router.post("/google/start")
async def google_start(request: Request, user: User = Depends(require_web_user)):
    """Send the user to Google's sign-in page (read-only Gmail access)."""
    form = await read_form(request)
    days = _days(form.get("days"))
    client = _google_client(request)
    if client is None:
        return _scan_page(request, user, error=GOOGLE_NOT_SET_UP, days=days, status_code=400)
    redirect_uri = str(request.url_for("google_callback"))
    if redirect_uri not in client.redirect_uris:
        # Google only sends people back to addresses registered in Google Cloud
        registered = client.redirect_uris[0] if client.redirect_uris else ""
        home = "{0.scheme}://{0.netloc}".format(urlsplit(registered)) if registered else ""
        hint = f"Open the app at {home} instead, or add" if home else "Add"
        return _scan_page(request, user, days=days, status_code=400, error=(
            f"Google sign-in is not allowed from this address. {hint} {redirect_uri} as an "
            "authorized redirect URI of your OAuth client in Google Cloud."))
    state = secrets.token_urlsafe(24)
    request.session["google_oauth"] = {"state": state, "days": days}
    return RedirectResponse(gmail_api.authorization_url(client, redirect_uri, state), status_code=303)


@router.get("/google/callback", name="google_callback", response_class=HTMLResponse)
async def google_callback(request: Request, code: str = "", state: str = "", error: str = "",
                          user: User = Depends(require_web_user), db: Session = Depends(get_db),
                          today: date = Depends(get_today)):
    """Google sends the user back here with a one-time code."""
    pending = request.session.pop("google_oauth", None)       # each sign-in can be used once
    if not isinstance(pending, dict) or not state or not secrets.compare_digest(state, str(pending.get("state", ""))):
        return _scan_page(request, user, status_code=400,
                          error="The Google sign-in could not be verified. Please start it again from this page.")
    days = _days(pending.get("days"))
    if error or not code:
        message = ("You cancelled the Google sign-in, so nothing was scanned." if error == "access_denied"
                   else "Google sign-in did not finish. Please try again.")
        return _scan_page(request, user, error=message, days=days, status_code=400)
    client = _google_client(request)
    if client is None:
        return _scan_page(request, user, error=GOOGLE_NOT_SET_UP, days=days, status_code=400)
    if not request.app.state.scan_throttle.allow(user.id):
        return _scan_page(request, user, error=THROTTLED, days=days, status_code=429)
    try:
        messages = await run_in_threadpool(gmail_api.scan_gmail, client, code,
                                           str(request.url_for("google_callback")), today - timedelta(days=days))
    except gmail_api.GmailError as problem:
        return _scan_page(request, user, error=str(problem), days=days, status_code=400)
    result = await run_in_threadpool(review, db, user, messages, today, days, request.app.state.ai_checker)
    return _results_page(request, user, result, "Gmail (signed in with Google)")


@router.post("/upload", response_class=HTMLResponse)
async def scan_upload_page(request: Request, user: User = Depends(require_web_user),
                           db: Session = Depends(get_db), today: date = Depends(get_today)):
    form = await read_form_data(request)
    days = _days(form.get("days"))
    uploads = [f for f in form.getlist("files") if isinstance(f, UploadFile) and f.filename]
    try:
        messages = messages_from_files(await read_email_files(uploads))
    except ValueError as error:
        return _scan_page(request, user, error=str(error), days=days, status_code=400)
    result = await run_in_threadpool(review, db, user, messages, today, days, request.app.state.ai_checker)
    return _results_page(request, user, result, "uploaded files")


@router.post("/add")
async def add_selected(request: Request, user: User = Depends(require_web_user), db: Session = Depends(get_db)):
    form = await read_form(request)
    try:
        count = min(int(form.get("count", "0")), 500)
    except ValueError:
        count = 0
    added, problems = [], []
    for i in range(count):
        if form.get(f"add_{i}") != "1":
            continue
        values = {field: form.get(f"{field}_{i}", "") for field in
                  ("name", "cost", "billing_cycle", "category", "next_payment", "notes")}
        clean, errors = service.validate_fields(values)
        if not errors:
            try:
                added.append(service.create_subscription(db, user, clean).name)
                continue
            except service.DuplicateNameError as error:
                errors = {"name": str(error)}
        problems.append(f"{values['name'] or 'Row ' + str(i + 1)}: {'; '.join(errors.values())}")

    if added:
        flash(request, f"Added {len(added)} subscription{'s' if len(added) != 1 else ''} from your email: "
                       + ", ".join(added) + ".")
    if problems:
        flash(request, "Not added: " + " | ".join(problems), kind="error")
    if not added and not problems:
        flash(request, "Nothing was selected, so nothing was added.", kind="error")
    return RedirectResponse("/subscriptions", status_code=303)
