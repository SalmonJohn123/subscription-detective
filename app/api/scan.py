"""
Email scan endpoints: find subscriptions in the last 30 days of email.

Three ways in:
- POST /api/scan/mailbox  - read your inbox over IMAP with an app password
- POST /api/scan/upload   - upload .eml or .mbox files you exported yourself
- Sign in with Google (Gmail API, read-only), for apps:
  POST /api/scan/google/start -> open auth_url in a sign-in browser -> Google ->
  /scan/google/callback -> <callback_scheme>://gmail?state=... -> POST /api/scan/google/finish

Both only *suggest*. Add the ones you want with POST /api/subscriptions.
Passwords and emails are never stored.
"""

from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from sqlalchemy.orm import Session

from app.api.schemas import (EmailEvidenceOut, GoogleFinishIn, GoogleStartIn, GoogleStartOut, GoogleStatusOut,
                             MailboxScanIn, ScanOut, ScanSuggestionOut)
from app.core.email_scan import MAX_UPLOAD_BYTES, apple_mail_link, messages_from_files
from app.db import get_db
from app.deps import get_today, require_api_user
from app.models import User
from app.services import gmail_api
from app.services.mailbox import MailboxError, fetch_recent
from app.services.scan_review import ScanReview, review

router = APIRouter(prefix="/api/scan", tags=["email scan"])

THROTTLED = "Too many mailbox scans. Please wait a few minutes and try again."
GOOGLE_NOT_SET_UP = ("Sign in with Google is not set up. Put the OAuth client file from Google Cloud in "
                     "instance/google_client.json (see the README).")
APP_CALLBACK_SCHEME = "subscriptiondetective"     # the iPhone app's sign-in browser listens for this


def google_client(request: Request) -> gmail_api.GoogleClient | None:
    return gmail_api.load_client(request.app.state.settings.google_client_file)


def google_redirect_uri(request: Request) -> str:
    return str(request.url_for("google_callback"))


def redirect_problem(client: gmail_api.GoogleClient, redirect_uri: str) -> str | None:
    """Google only sends people back to addresses registered in Google Cloud."""
    if redirect_uri in client.redirect_uris:
        return None
    registered = client.redirect_uris[0] if client.redirect_uris else ""
    home = "{0.scheme}://{0.netloc}".format(urlsplit(registered)) if registered else ""
    hint = f"Open the app at {home} instead, or add" if home else "Add"
    return (f"Google sign-in is not allowed from this address. {hint} {redirect_uri} as an "
            "authorized redirect URI of your OAuth client in Google Cloud.")


def scan_out(result: ScanReview) -> ScanOut:
    return ScanOut(
        emails_checked=result.emails_checked, since=result.since,
        suggestions=[
            ScanSuggestionOut(
                name=s.candidate.name, status=s.status, cost=s.candidate.cost, currency=s.candidate.currency,
                billing_cycle=s.candidate.billing_cycle, cycle_guessed=s.candidate.cycle_guessed,
                next_payment=s.candidate.next_payment, next_payment_estimated=s.candidate.next_payment_estimated,
                category=s.category, kind=s.candidate.kind, confidence=s.candidate.confidence, note=s.note,
                emails=[EmailEvidenceOut(date=m.date, sender=m.sender_name or m.sender_email, subject=m.subject,
                                         message_id=m.message_id, link=m.link or None,
                                         mail_app_link=apple_mail_link(m.message_id) or None)
                        for m in s.candidate.emails[:5]],
            )
            for s in result.suggestions
        ],
    )


def scan_mailbox(request: Request, db: Session, user: User, provider: str, address: str,
                 password: str, days: int, today: date) -> ScanReview:
    """Shared by the API and the web page. Raises MailboxError or PermissionError (throttled)."""
    if not request.app.state.scan_throttle.allow(user.id):
        raise PermissionError(THROTTLED)
    messages = fetch_recent(provider, address, password, since=today - timedelta(days=days))
    return review(db, user, messages, today, days)


@router.post("/mailbox", response_model=ScanOut)
def mailbox(body: MailboxScanIn, request: Request, user: User = Depends(require_api_user),
            db: Session = Depends(get_db), today: date = Depends(get_today)):
    """Scan your inbox for receipts, renewals, trials, price changes and cancellations.

    Needs an **app password** (Gmail, Yahoo, iCloud and AOL all offer them), not your
    normal password. The inbox is opened read-only; nothing is stored."""
    try:
        result = scan_mailbox(request, db, user, body.provider, body.email,
                              body.app_password.get_secret_value(), body.days, today)
    except PermissionError as error:
        raise HTTPException(status_code=429, detail=str(error)) from None
    except MailboxError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    return scan_out(result)


async def read_email_files(files: list[UploadFile]) -> list[tuple[str, bytes]]:
    out, total = [], 0
    for upload in files:
        data = await upload.read(MAX_UPLOAD_BYTES + 1 - total)
        total += len(data)
        if total > MAX_UPLOAD_BYTES:
            raise ValueError(f"The files are too large together (limit {MAX_UPLOAD_BYTES // 1_000_000} MB).")
        if upload.filename:
            out.append((upload.filename, data))
    return out


@router.post("/upload", response_model=ScanOut)
async def upload(files: list[UploadFile] = File(description=".eml files and / or .mbox exports"),
                 days: int = Query(30, ge=1, le=365, description="How many days back to look"),
                 user: User = Depends(require_api_user), db: Session = Depends(get_db),
                 today: date = Depends(get_today)):
    """Scan emails you exported yourself (.eml files, or an .mbox file such as a Google Takeout export)."""
    try:
        messages = messages_from_files(await read_email_files(files))
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return scan_out(review(db, user, messages, today, days))


@router.get("/google", response_model=GoogleStatusOut)
def google_status(request: Request, user: User = Depends(require_api_user)):
    """Whether "Sign in with Google" can be offered for Gmail."""
    return GoogleStatusOut(ready=google_client(request) is not None, redirect_uri=google_redirect_uri(request))


@router.post("/google/start", response_model=GoogleStartOut)
def google_start(body: GoogleStartIn, request: Request, user: User = Depends(require_api_user)):
    """Start Sign in with Google (read-only Gmail access) from an app."""
    client = google_client(request)
    if client is None:
        raise HTTPException(status_code=400, detail=GOOGLE_NOT_SET_UP)
    redirect_uri = google_redirect_uri(request)
    if problem := redirect_problem(client, redirect_uri):
        raise HTTPException(status_code=400, detail=problem)
    state = request.app.state.google_app_signins.start(user.id, body.days)
    return GoogleStartOut(auth_url=gmail_api.authorization_url(client, redirect_uri, state),
                          callback_scheme=APP_CALLBACK_SCHEME)


@router.post("/google/finish", response_model=ScanOut)
def google_finish(body: GoogleFinishIn, request: Request, user: User = Depends(require_api_user),
                  db: Session = Depends(get_db), today: date = Depends(get_today)):
    """After Google sent the user back to the app: read Gmail, then withdraw the access.
    Takes up to about a minute and a half (Gmail limits how fast apps may read)."""
    pending = request.app.state.google_app_signins.take(body.state, user.id)
    if pending is None:
        raise HTTPException(status_code=400, detail="The Google sign-in could not be verified. Please start it again.")
    if pending["error"]:
        raise HTTPException(status_code=400, detail=(
            "You cancelled the Google sign-in, so nothing was scanned." if pending["error"] == "access_denied"
            else "Google sign-in did not finish. Please try again."))
    client = google_client(request)
    if client is None:
        raise HTTPException(status_code=400, detail=GOOGLE_NOT_SET_UP)
    if not request.app.state.scan_throttle.allow(user.id):
        raise HTTPException(status_code=429, detail=THROTTLED)
    days = pending["days"]
    try:
        messages = gmail_api.scan_gmail(client, pending["code"], google_redirect_uri(request),
                                        today - timedelta(days=days))
    except gmail_api.GmailError as problem:
        raise HTTPException(status_code=400, detail=str(problem)) from None
    return scan_out(review(db, user, messages, today, days))
