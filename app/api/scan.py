"""
Email scan endpoints: find subscriptions in the last 30 days of email.

Two ways in:
- POST /api/scan/mailbox  - read your inbox over IMAP with an app password
- POST /api/scan/upload   - upload .eml or .mbox files you exported yourself

Both only *suggest*. Add the ones you want with POST /api/subscriptions.
Passwords and emails are never stored.
"""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.schemas import AiCheckOut, AiRejectedOut, EmailEvidenceOut, MailboxScanIn, ScanOut, ScanSuggestionOut
from app.core.email_scan import MAX_UPLOAD_BYTES, messages_from_files
from app.db import get_db
from app.deps import get_today, require_api_user
from app.models import User
from app.services.mailbox import MailboxError, fetch_recent
from app.services.scan_review import ScanReview, review

router = APIRouter(prefix="/api/scan", tags=["email scan"])

THROTTLED = "Too many mailbox scans. Please wait a few minutes and try again."


def scan_out(result: ScanReview) -> ScanOut:
    return ScanOut(
        emails_checked=result.emails_checked, since=result.since,
        suggestions=[
            ScanSuggestionOut(
                name=s.candidate.name, status=s.status, cost=s.candidate.cost, currency=s.candidate.currency,
                billing_cycle=s.candidate.billing_cycle, cycle_guessed=s.candidate.cycle_guessed,
                next_payment=s.candidate.next_payment, next_payment_estimated=s.candidate.next_payment_estimated,
                category=s.category, kind=s.candidate.kind, confidence=s.candidate.confidence, note=s.note,
                emails=[EmailEvidenceOut(date=m.date, sender=m.sender_name or m.sender_email, subject=m.subject)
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


def scan_mailbox(request: Request, db: Session, user: User, provider: str, address: str,
                 password: str, days: int, today: date) -> ScanReview:
    """Shared by the API and the web page. Raises MailboxError or PermissionError (throttled)."""
    if not request.app.state.scan_throttle.allow(user.id):
        raise PermissionError(THROTTLED)
    messages = fetch_recent(provider, address, password, since=today - timedelta(days=days))
    return review(db, user, messages, today, days, request.app.state.ai_checker)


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
async def upload(request: Request, files: list[UploadFile] = File(description=".eml files and / or .mbox exports"),
                 days: int = Query(30, ge=1, le=365, description="How many days back to look"),
                 user: User = Depends(require_api_user), db: Session = Depends(get_db),
                 today: date = Depends(get_today)):
    """Scan emails you exported yourself (.eml files, or an .mbox file such as a Google Takeout export)."""
    try:
        messages = messages_from_files(await read_email_files(files))
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return scan_out(await run_in_threadpool(review, db, user, messages, today, days,
                                            request.app.state.ai_checker))
