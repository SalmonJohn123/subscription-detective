"""
CSV export and import for one user.

Import always works in two steps:
1. preview (dry_run=True): check every row and report what would happen,
   without changing anything;
2. apply (dry_run=False): add / update the valid rows. Rows with errors are
   skipped, never half-imported.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from sqlalchemy.orm import Session

from app.core.csv_format import CsvFormatError, read_records, write_csv
from app.models import User
from app.services import subscriptions as service

MODES = ("skip", "update")        # what to do when a name already exists


@dataclass
class ImportRow:
    line: int                     # line number in the file (the header is line 1)
    values: dict[str, str]        # what the file said, for showing in the preview
    status: str                   # "new", "update", "skip" or "error"
    errors: dict[str, str] = field(default_factory=dict)
    category: str = ""            # the category it will get (detected if the file left it empty)
    clean: dict = field(default_factory=dict, repr=False)


@dataclass
class ImportReport:
    rows: list[ImportRow] = field(default_factory=list)
    file_error: str | None = None
    ignored_columns: list[str] = field(default_factory=list)
    applied: bool = False

    def count(self, status: str) -> int:
        return sum(1 for row in self.rows if row.status == status)

    @property
    def counts(self) -> dict[str, int]:
        return {status: self.count(status) for status in ("new", "update", "skip", "error")}

    @property
    def changes(self) -> int:
        return self.count("new") + self.count("update")


def export_csv(db: Session, user: User, today: date) -> str:
    """All of the user's subscriptions as CSV text. The date is the next payment still to come."""
    return write_csv([
        {"name": s.name, "cost": f"{s.cost:.2f}", "billing_cycle": s.billing_cycle,
         "category": s.category, "next_payment": service.effective_next_payment(s, today).isoformat(),
         "notes": s.notes or ""}
        for s in service.list_subscriptions(db, user)
    ])


def import_csv(db: Session, user: User, text: str, *, mode: str = "skip", dry_run: bool = True) -> ImportReport:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}.")
    try:
        records, ignored = read_records(text)
    except CsvFormatError as error:
        return ImportReport(file_error=str(error))

    report = ImportReport(ignored_columns=ignored)
    existing = {s.name_key: s for s in service.list_subscriptions(db, user)}
    first_line_of: dict[str, int] = {}        # name -> line where it first appeared in this file

    for line, values in records:
        clean, errors = service.validate_fields(values)
        key = clean.get("name", "").lower()
        if key and key in first_line_of:
            errors["name"] = f"Same name as line {first_line_of[key]} of this file."
        elif key:
            first_line_of[key] = line

        if errors:
            status = "error"
        elif key in existing:
            status = "update" if mode == "update" else "skip"
        else:
            status = "new"

        # The category it will end up with, worked out the same way as when saving
        if status == "error":
            category = ""
        elif status == "skip":
            category = existing[key].category
        elif clean.get("category"):
            category = service.resolve_category(db, user, clean["category"], clean["name"])
        elif status == "update":
            clean.pop("category", None)       # empty category in the file: keep the current one
            category = existing[key].category
        else:
            category = service.resolve_category(db, user, "", clean["name"])
        report.rows.append(ImportRow(line, values, status, errors, category, clean))

    if not dry_run:
        for row in report.rows:
            if row.status == "new":
                sub = service.create_subscription(db, user, row.clean)
                row.category = sub.category
            elif row.status == "update":
                sub = service.update_subscription(db, user, existing[row.clean["name"].lower()], row.clean)
                row.category = sub.category
        report.applied = True
    return report


TEMPLATE_CSV = write_csv([
    {"name": "Netflix", "cost": "15.49", "billing_cycle": "monthly", "category": "",
     "next_payment": "2026-12-15", "notes": "Leave category empty to detect it"},
    {"name": "Cloud Backup", "cost": "99.99", "billing_cycle": "yearly", "category": "Software",
     "next_payment": "2027-03-01", "notes": ""},
])
