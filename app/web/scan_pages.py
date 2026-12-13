"""Email scan pages: choose how to scan -> review suggestions -> add the ones you pick."""

from __future__ import annotations

import logging
import secrets
from datetime import date, timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.api.scan import THROTTLED
from app.core.billing import CYCLES
from app.db import get_db
from app.deps import get_today, require_web_user
from app.models import User
from app.security import read_form, read_form_data
from app.services import gmail_api, skipped_senders
from app.services import subscriptions as service
from app.services.scan_jobs import ScanJob
from app.services.scan_review import ScanReview, review
from app.web.templating import flash, render

router = APIRouter(prefix="/scan", include_in_schema=False)
log = logging.getLogger(__name__)

# Every Google scan reads the last year, thoroughly (about 7 minutes; see gmail_api.THOROUGH)
SCAN_DAYS = 365
GOOGLE_NOT_SET_UP = ("Sign in with Google is not set up. Put the OAuth client file from Google Cloud in "
                     "instance/google_client.json (see the README).")


def _google_client(request) -> gmail_api.GoogleClient | None:
    return gmail_api.load_client(request.app.state.settings.google_client_file)


def _scan_page(request, user, *, error=None, status_code=200):
    return render(request, "scan.html", {
        "error": error, "google_ready": _google_client(request) is not None,
    }, user=user, status_code=status_code)


def _results_page(request, user, result: ScanReview, source: str):
    return render(request, "scan_results.html", {"result": result, "source": source, "cycles": CYCLES},
                  user=user)


@router.get("", response_class=HTMLResponse)
def scan_page(request: Request, user: User = Depends(require_web_user)):
    return _scan_page(request, user)


@router.post("/google/start")
async def google_start(request: Request, user: User = Depends(require_web_user)):
    """Send the user to Google's sign-in page (read-only Gmail access)."""
    form = await read_form(request)
    client = _google_client(request)
    if client is None:
        return _scan_page(request, user, error=GOOGLE_NOT_SET_UP, status_code=400)
    if request.app.state.scan_jobs.running(user.id):
        return RedirectResponse("/scan/progress", status_code=303)
    redirect_uri = str(request.url_for("google_callback"))
    if redirect_uri not in client.redirect_uris:
        # Google only sends people back to addresses registered in Google Cloud
        registered = client.redirect_uris[0] if client.redirect_uris else ""
        home = "{0.scheme}://{0.netloc}".format(urlsplit(registered)) if registered else ""
        hint = f"Open the app at {home} instead, or add" if home else "Add"
        return _scan_page(request, user, status_code=400, error=(
            f"Google sign-in is not allowed from this address. {hint} {redirect_uri} as an "
            "authorized redirect URI of your OAuth client in Google Cloud."))
    state = secrets.token_urlsafe(24)
    request.session["google_oauth"] = {"state": state}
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
    days = SCAN_DAYS
    if error or not code:
        message = ("You cancelled the Google sign-in, so nothing was scanned." if error == "access_denied"
                   else "Google sign-in did not finish. Please try again.")
        return _scan_page(request, user, error=message, status_code=400)
    client = _google_client(request)
    if client is None:
        return _scan_page(request, user, error=GOOGLE_NOT_SET_UP, status_code=400)
    if request.app.state.scan_jobs.running(user.id):
        return RedirectResponse("/scan/progress", status_code=303)
    if not request.app.state.scan_throttle.allow(user.id):
        return _scan_page(request, user, error=THROTTLED, status_code=429)
    app, user_id, redirect_uri = request.app, user.id, str(request.url_for("google_callback"))
    limits = gmail_api.THOROUGH

    def work(job: ScanJob) -> None:
        """Runs in the background: sign in with the code, read Gmail, review the emails.
        The AI check starts on each email as soon as it is downloaded (Gmail's quota makes
        downloading slow), so most answers are ready when the download is done."""
        checker = app.state.ai_checker
        early = None
        try:
            with app.state.session_factory() as session:
                owner = session.get(User, user_id)
                skip = skipped_senders.skip_set(session, owner)
                early = checker.early(skip) if checker else None
                messages, search = gmail_api.scan_gmail(client, code, redirect_uri, today - timedelta(days=days),
                                                        today, skip, limits, job.stats,
                                                        on_message=early.add if early else None)
                job.result = review(session, owner, messages, today, days, checker, search, skip,
                                    progress=job.stats, early=early)
        except gmail_api.GmailError as problem:
            job.error, job.status_code = str(problem), 400
        except Exception:
            log.exception("Gmail scan failed")
            job.error, job.status_code = "The scan stopped unexpectedly. Please try again.", 500
        finally:
            if early is not None:
                early.close()               # a failed scan: drop questions not asked yet

    request.app.state.scan_jobs.start(user.id, ScanJob(days=days, detail="thorough"), work)
    return RedirectResponse("/scan/progress", status_code=303)


@router.get("/progress", response_class=HTMLResponse)
def scan_progress(request: Request, user: User = Depends(require_web_user)):
    """How far the Google scan is; becomes the results page when it is done."""
    jobs = request.app.state.scan_jobs
    job = jobs.get(user.id)
    if job is None:
        flash(request, "No scan is running. Start one below.", kind="error")
        return RedirectResponse("/scan", status_code=303)
    if not job.finished:
        return render(request, "scan_progress.html", {"job": job}, user=user)
    jobs.pop_finished(user.id)
    if job.error or job.result is None:
        return _scan_page(request, user, error=job.error or "The scan did not finish.",
                          status_code=job.status_code if job.error else 500)
    return _results_page(request, user, job.result, "Gmail (signed in with Google)")


@router.post("/skip-senders")
async def skip_senders(request: Request, user: User = Depends(require_web_user), db: Session = Depends(get_db)):
    """Senders ticked on the results page: future scans leave them out."""
    form = await read_form_data(request)
    try:
        added = skipped_senders.add(db, user, [str(v) for v in form.getlist("domain")][:200])
    except ValueError as error:
        flash(request, str(error), kind="error")
        return RedirectResponse("/scan", status_code=303)
    if added:
        flash(request, "Future scans will skip " + ", ".join(added) + ". Undo this in Settings.")
    else:
        flash(request, "No new senders to skip.", kind="error")
    return RedirectResponse("/scan", status_code=303)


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
                  ("name", "cost", "billing_cycle", "category", "next_payment", "notes", "trial")}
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
