"""
Email scan endpoints for developers and tests.

- POST /api/scan/upload   - scan .eml or .mbox files (e.g. examples/sample-emails.mbox)

People scan their Gmail on the web page (Sign in with Google). Scans only *suggest*:
add the ones you want with POST /api/subscriptions. Emails are never stored.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.schemas import (AiCheckOut, AiRejectedOut, EmailEvidenceOut, ScanOut, ScanSuggestionOut,
                             SkippedSendersIn, SkippedSendersOut)
from app.core.email_scan import MAX_UPLOAD_BYTES, NOT_SUBSCRIPTION_DOMAINS, messages_from_files
from app.db import get_db
from app.deps import get_today, require_api_user
from app.models import User
from app.services import skipped_senders
from app.services.scan_review import ScanReview, review

router = APIRouter(prefix="/api/scan", tags=["email scan"])

THROTTLED = "Too many email scans. Please wait a few minutes and try again."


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
