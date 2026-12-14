"""
Email scan endpoints.

Gmail (Sign in with Google), for apps; the web page has its own pages for the same scan:
- GET  /api/scan/google        - is Sign in with Google set up?
- POST /api/scan/google/start  - open auth_url in a sign-in sheet; Google sends it to
                                 /scan/google/callback, which starts the background scan and
                                 hands back to <callback_scheme>://gmail
- GET  /api/scan/status        - how far the scan is; the suggestions once it is done

For developers and tests:
- POST /api/scan/upload        - scan .eml or .mbox files (e.g. examples/sample-emails.mbox)

Scans only *suggest*: add the ones you want with POST /api/subscriptions. Emails are never stored.
"""

from __future__ import annotations

from datetime import date
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.schemas import (AiCheckOut, AiRejectedOut, EmailEvidenceOut, GoogleStartOut, GoogleStatusOut,
                             ScanOut, ScanStatusOut, ScanSuggestionOut, SkippedSendersIn, SkippedSendersOut)
from app.core.email_scan import MAX_UPLOAD_BYTES, NOT_SUBSCRIPTION_DOMAINS, apple_mail_link, messages_from_files
from app.db import get_db
from app.deps import get_today, require_api_user
from app.models import User
from app.services import gmail_api, skipped_senders
from app.services.scan_jobs import fail_scan, start_gmail_scan
from app.services.scan_review import ScanReview, review

router = APIRouter(prefix="/api/scan", tags=["email scan"])

THROTTLED = "Too many email scans. Please wait a few minutes and try again."
GOOGLE_NOT_SET_UP = ("Sign in with Google is not set up. Put the OAuth client file from Google Cloud in "
                     "instance/google_client.json (see the README).")
CANCELLED = "You cancelled the Google sign-in, so nothing was scanned."
NOT_FINISHED = "Google sign-in did not finish. Please try again."
APP_CALLBACK_SCHEME = "subscriptiondetective"     # the iPhone app's sign-in sheet listens for this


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


def start_app_scan(request: Request, user_id: int, code: str, error: str, today: date) -> None:
    """Google came back to a sign-in started in the iPhone app: start that user's background
    scan, or record why it could not start (the app reads it from GET /api/scan/status)."""
    app = request.app
    if app.state.scan_jobs.running(user_id):
        return                                       # the app follows the scan already running
    client = google_client(request)
    if error or not code:
        fail_scan(app, user_id, CANCELLED if error == "access_denied" else NOT_FINISHED)
    elif client is None:
        fail_scan(app, user_id, GOOGLE_NOT_SET_UP)
    elif not app.state.scan_throttle.allow(user_id):
        fail_scan(app, user_id, THROTTLED, 429)
    else:
        start_gmail_scan(app, user_id, client, code, google_redirect_uri(request), today)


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
        ai_check=None if result.ai is None else AiCheckOut(
            model=result.ai.model, checked=result.ai.checked, skipped=result.ai.skipped,
            rejected=[AiRejectedOut(date=r.message.date, sender=r.message.sender_name or r.message.sender_email,
                                    subject=r.message.subject, kind=r.kind, reason=r.reason)
                      for r in result.ai.rejected],
        ),
    )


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
async def upload(request: Request, files: list[UploadFile] = File(description=".eml files and / or .mbox exports"),
                 days: int = Query(30, ge=1, le=365, description="How many days back to look"),
                 user: User = Depends(require_api_user), db: Session = Depends(get_db),
                 today: date = Depends(get_today)):
    """Scan emails you exported yourself (.eml files, or an .mbox file such as a Google Takeout export)."""
    try:
        messages = messages_from_files(await read_email_files(files))
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return scan_out(await run_in_threadpool(review, db, user, messages, today, days, request.app.state.ai_checker,
                                            None, skipped_senders.skip_set(db, user)))


def _skipped(db: Session, user: User) -> SkippedSendersOut:
    return SkippedSendersOut(yours=skipped_senders.list_yours(db, user), built_in=sorted(NOT_SUBSCRIPTION_DOMAINS))


@router.get("/skipped-senders", response_model=SkippedSendersOut)
def list_skipped(user: User = Depends(require_api_user), db: Session = Depends(get_db)):
    """Senders that scans leave out completely (they never send subscriptions)."""
    return _skipped(db, user)


@router.post("/skipped-senders", response_model=SkippedSendersOut)
def add_skipped(body: SkippedSendersIn, user: User = Depends(require_api_user), db: Session = Depends(get_db)):
    """Skip more senders in future scans. Values that are not a domain or address are ignored."""
    try:
        skipped_senders.add(db, user, body.domains)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return _skipped(db, user)


@router.delete("/skipped-senders/{domain}", response_model=SkippedSendersOut)
def remove_skipped(domain: str, user: User = Depends(require_api_user), db: Session = Depends(get_db)):
    """Let scans look at this sender again."""
    if not skipped_senders.remove(db, user, domain):
        raise HTTPException(status_code=404, detail="That sender is not in your skipped list.")
    return _skipped(db, user)


@router.get("/google", response_model=GoogleStatusOut)
def google_status(request: Request, user: User = Depends(require_api_user)):
    """Whether "Sign in with Google" can be offered for Gmail."""
    return GoogleStatusOut(ready=google_client(request) is not None, redirect_uri=google_redirect_uri(request))


@router.post("/google/start", response_model=GoogleStartOut)
def google_start(request: Request, user: User = Depends(require_api_user)):
    """Start Sign in with Google (read-only Gmail access) from an app. The scan reads the last
    year of email in the background (a large scan can take 13 minutes or longer); follow it
    with GET /api/scan/status."""
    client = google_client(request)
    if client is None:
        raise HTTPException(status_code=400, detail=GOOGLE_NOT_SET_UP)
    if request.app.state.scan_jobs.running(user.id):
        raise HTTPException(status_code=409, detail="A scan is already running. Follow it with GET /api/scan/status.")
    redirect_uri = google_redirect_uri(request)
    if problem := redirect_problem(client, redirect_uri):
        raise HTTPException(status_code=400, detail=problem)
    state = request.app.state.google_app_signins.start(user.id)
    return GoogleStartOut(auth_url=gmail_api.authorization_url(client, redirect_uri, state),
                          callback_scheme=APP_CALLBACK_SCHEME)


@router.get("/status", response_model=ScanStatusOut)
def scan_status(request: Request, user: User = Depends(require_api_user)):
    """The background Gmail scan: running (with its stage and progress), done (with the
    suggestions) or failed. A finished scan is kept for a while, so asking again is safe."""
    job = request.app.state.scan_jobs.get(user.id)
    if job is None:
        return ScanStatusOut(state="none")
    stats = job.stats
    if not job.finished:
        return ScanStatusOut(state="running", stage=stats.stage or "Starting", done=stats.done, total=stats.total,
                             seconds=job.seconds)
    if job.error or job.result is None:
        return ScanStatusOut(state="failed", seconds=job.seconds, error=job.error or "The scan did not finish.")
    return ScanStatusOut(state="done", seconds=job.seconds, result=scan_out(job.result))
