"""CSV export and import (require sign-in)."""

from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.api.schemas import ImportReportOut, ImportRowOut
from app.core.csv_format import MAX_BYTES, CsvFormatError, decode
from app.db import get_db
from app.deps import get_today, require_api_user
from app.models import User
from app.services.csv_transfer import ImportReport, export_csv, import_csv

router = APIRouter(prefix="/api", tags=["import / export"])

CSV_BOM = "﻿"      # lets Excel recognise the file as UTF-8 (so names like "Café" survive)


def csv_download(text: str, filename: str) -> Response:
    return Response(content=CSV_BOM + text, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


async def read_upload(file: UploadFile) -> str:
    """The uploaded file as text (raises CsvFormatError if too big or unreadable)."""
    data = await file.read(MAX_BYTES + 1)
    return decode(data)


def report_out(report: ImportReport) -> ImportReportOut:
    return ImportReportOut(
        applied=report.applied, counts=report.counts, ignored_columns=report.ignored_columns,
        rows=[ImportRowOut(line=r.line, status=r.status, name=r.values.get("name", ""),
                           category=r.category, errors=r.errors) for r in report.rows],
    )


@router.get("/export.csv", response_class=Response,
            responses={200: {"content": {"text/csv": {}}, "description": "A CSV file"}})
def export(user: User = Depends(require_api_user), db: Session = Depends(get_db),
           today: date = Depends(get_today)):
    """Download all your subscriptions as a CSV file (opens in Excel / Google Sheets)."""
    return csv_download(export_csv(db, user, today), f"subscriptions-{today.isoformat()}.csv")


@router.post("/import", response_model=ImportReportOut)
async def import_file(
    file: UploadFile = File(description="CSV with columns name, cost, billing_cycle, next_payment "
                                        "(category and notes optional)"),
    mode: Literal["skip", "update"] = Query("skip", description="What to do when a name already exists"),
    dry_run: bool = Query(True, description="true = only check the file and report; false = import"),
    user: User = Depends(require_api_user), db: Session = Depends(get_db),
):
    """Import subscriptions from a CSV file. Try it with dry_run=true first:
    nothing changes, and you see what would be added, updated, skipped or rejected.
    With dry_run=false the valid rows are imported and rows with errors are skipped."""
    try:
        text = await read_upload(file)
    except CsvFormatError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    report = import_csv(db, user, text, mode=mode, dry_run=dry_run)
    if report.file_error:
        raise HTTPException(status_code=422, detail=report.file_error)
    return report_out(report)
