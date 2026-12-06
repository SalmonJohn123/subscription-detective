"""Pages for exporting to CSV and importing from CSV (upload -> preview -> confirm)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.api.transfer import csv_download, read_upload
from app.core.csv_format import COLUMNS, MAX_ROWS, CsvFormatError
from app.db import get_db
from app.deps import get_today, require_web_user
from app.models import User
from app.security import read_form, read_form_data
from app.services.csv_transfer import MODES, TEMPLATE_CSV, export_csv, import_csv
from app.web.templating import flash, render

router = APIRouter(include_in_schema=False)


def _upload_page(request, user, *, error=None, mode="skip", status_code=200):
    return render(request, "import.html", {"error": error, "mode": mode, "columns": COLUMNS,
                                           "max_rows": MAX_ROWS}, user=user, status_code=status_code)


@router.get("/subscriptions/export.csv")
def export(user: User = Depends(require_web_user), db: Session = Depends(get_db),
           today: date = Depends(get_today)):
    return csv_download(export_csv(db, user, today), f"subscriptions-{today.isoformat()}.csv")


@router.get("/import/template.csv")
def template(user: User = Depends(require_web_user)):
    return csv_download(TEMPLATE_CSV, "subscriptions-template.csv")


@router.get("/import", response_class=HTMLResponse)
def upload_page(request: Request, user: User = Depends(require_web_user)):
    return _upload_page(request, user)


@router.post("/import/preview", response_class=HTMLResponse)
async def preview(request: Request, user: User = Depends(require_web_user), db: Session = Depends(get_db)):
    form = await read_form_data(request)
    mode = form.get("mode") if form.get("mode") in MODES else "skip"
    upload = form.get("file")
    if not isinstance(upload, UploadFile) or not upload.filename:
        return _upload_page(request, user, error="Please choose a CSV file.", mode=mode, status_code=400)
    try:
        text = await read_upload(upload)
    except CsvFormatError as error:
        return _upload_page(request, user, error=str(error), mode=mode, status_code=400)

    report = import_csv(db, user, text, mode=mode, dry_run=True)       # nothing is saved yet
    if report.file_error:
        return _upload_page(request, user, error=report.file_error, mode=mode, status_code=400)
    return render(request, "import_preview.html", {
        "report": report, "mode": mode, "csv_text": text, "filename": upload.filename,
    }, user=user)


@router.post("/import/confirm")
async def confirm(request: Request, user: User = Depends(require_web_user), db: Session = Depends(get_db)):
    # The preview page sends the same file text back, so nothing has to be stored
    # on the server between the two steps. It is checked again from scratch here.
    form = await read_form(request)
    mode = form.get("mode") if form.get("mode") in MODES else "skip"
    report = import_csv(db, user, form.get("csv_text", ""), mode=mode, dry_run=False)
    if report.file_error:
        return _upload_page(request, user, error=report.file_error, mode=mode, status_code=400)

    counts = report.counts
    parts = [f"{counts['new']} added"]
    if counts["update"]:
        parts.append(f"{counts['update']} updated")
    if counts["skip"]:
        parts.append(f"{counts['skip']} skipped (already existed)")
    if counts["error"]:
        n = counts["error"]
        parts.append(f"{n} row{'' if n == 1 else 's'} with errors left out")
    flash(request, "Import finished: " + ", ".join(parts) + ".")
    return RedirectResponse("/subscriptions", status_code=303)
