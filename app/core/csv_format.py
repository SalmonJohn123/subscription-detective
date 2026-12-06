"""
Reading and writing subscription CSV files (spreadsheet files: one row per
subscription, columns separated by commas).

Reading is forgiving, because people make these files by hand or in Excel:
- column names can vary ("Price" or "cost", "Next billing date", "名称", ...)
- columns can be in any order; unknown columns are ignored
- commas, semicolons or tabs as separators (Excel uses ; in some countries)
- dates as 2026-12-15, 12/15/2026 (what US Excel saves) or 2026/12/15
- billing cycles as "monthly", "month", "annual", "每月", ...

This module only turns text into rows of strings; checking the values
(is the cost a number? is the date real?) is done by the same validation the
forms and the API use.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date

MAX_BYTES = 1_000_000        # 1 MB is far more than any personal subscription list
MAX_ROWS = 1000

# The columns we write, in this order; also the "canonical" field names
COLUMNS = ("name", "cost", "billing_cycle", "category", "next_payment", "notes")
REQUIRED = ("name", "cost", "billing_cycle", "next_payment")

# Accepted column names (compared after lowercasing and removing spaces, _ and -)
HEADER_ALIASES = {
    "name": ["name", "service", "subscription", "title", "名称", "名字", "订阅", "服务"],
    "cost": ["cost", "price", "amount", "fee", "价格", "金额", "费用"],
    "billing_cycle": ["billingcycle", "cycle", "frequency", "billing", "period", "interval",
                      "周期", "付款周期", "扣款周期"],
    "category": ["category", "type", "group", "分类", "类别", "类型"],
    "next_payment": ["nextpayment", "nextpaymentdate", "nextbilling", "nextbillingdate", "nextcharge",
                     "renewal", "renewaldate", "renews", "duedate", "nextdue", "date",
                     "下次付款", "下次扣款", "下次付款日期", "续费日期", "日期"],
    "notes": ["notes", "note", "comment", "comments", "description", "备注", "说明"],
}
_HEADER_LOOKUP = {alias: field for field, aliases in HEADER_ALIASES.items() for alias in aliases}

CYCLE_ALIASES = {
    "week": "weekly", "wk": "weekly", "every week": "weekly", "每周": "weekly", "周付": "weekly",
    "month": "monthly", "mo": "monthly", "every month": "monthly", "per month": "monthly",
    "每月": "monthly", "月付": "monthly", "月": "monthly",
    "quarter": "quarterly", "every 3 months": "quarterly", "每季度": "quarterly", "季付": "quarterly",
    "year": "yearly", "annual": "yearly", "annually": "yearly", "every year": "yearly",
    "per year": "yearly", "每年": "yearly", "年付": "yearly", "年": "yearly",
}

# Spreadsheet apps treat a cell starting with one of these as a formula.
# On export we put a ' in front so the text stays text ("CSV injection" protection).
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


class CsvFormatError(ValueError):
    """The file as a whole cannot be used (wrong encoding, no header, missing columns, ...)."""


# ============================================================
# Reading
# ============================================================
def decode(data: bytes) -> str:
    """Bytes of an uploaded file -> text. UTF-8 (with or without Excel's BOM), else Windows-1252."""
    if len(data) > MAX_BYTES:
        raise CsvFormatError(f"The file is too large (limit {MAX_BYTES // 1_000_000} MB).")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise CsvFormatError("Could not read the file. In Excel, use Save As > \"CSV UTF-8\".")


def _header_key(text: str) -> str:
    return re.sub(r"[\s_\-]+", "", text.strip().lower())


def normalize_cycle(text: str) -> str:
    value = " ".join(text.strip().lower().split())
    return CYCLE_ALIASES.get(value, value)


def normalize_date(text: str) -> str:
    """Rewrite common spreadsheet date formats as YYYY-MM-DD (anything else is left alone,
    so validation can report it)."""
    value = text.strip()
    value = re.sub(r"[ T]00:00(:00)?$", "", value)            # "2026-12-15 00:00:00"
    try:
        if m := re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", value):     # 2026-1-5, 2026/12/15
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        if m := re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", value):             # 12/15/2026 (US)
            return date(int(m[3]), int(m[1]), int(m[2])).isoformat()
    except ValueError:
        pass                                                  # e.g. 2026-02-30: let validation explain
    return value


def unguard(text: str) -> str:
    """Undo the export protection: "'=Fun Club" -> "=Fun Club"."""
    if text.startswith("'") and text[1:2] and text[1] in _FORMULA_START:
        return text[1:]
    return text


def _sniff_dialect(text: str):
    try:
        return csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        return csv.excel                                       # plain commas


def read_records(text: str) -> tuple[list[tuple[int, dict[str, str]]], list[str]]:
    """Parse CSV text into (line number, {field: value}) records.

    Returns (records, ignored column names). Raises CsvFormatError if the file
    cannot be used at all."""
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise CsvFormatError(f"The file is too large (limit {MAX_BYTES // 1_000_000} MB).")
    reader = csv.reader(io.StringIO(text.lstrip("﻿")), _sniff_dialect(text))

    try:
        header = next(row for row in reader if any(cell.strip() for cell in row))
    except StopIteration:
        raise CsvFormatError("The file is empty.") from None
    except csv.Error as error:
        raise CsvFormatError(f"This does not look like a CSV file ({error}).") from None

    columns: dict[str, int] = {}
    ignored = []
    for index, title in enumerate(header):
        field = _HEADER_LOOKUP.get(_header_key(title))
        if field is None:
            if title.strip():
                ignored.append(title.strip())
        elif field in columns:
            raise CsvFormatError(f"Two columns both mean \"{field}\": please remove one.")
        else:
            columns[field] = index

    missing = [field for field in REQUIRED if field not in columns]
    if missing:
        raise CsvFormatError(
            f"Missing column(s): {', '.join(missing)}. The first row must name the columns, "
            f"for example: {','.join(COLUMNS)}")

    records = []
    try:
        for row in reader:
            if not any(cell.strip() for cell in row):
                continue                                       # skip blank lines
            if len(records) >= MAX_ROWS:
                raise CsvFormatError(f"Too many rows: at most {MAX_ROWS} subscriptions per file.")
            values = {field: unguard(row[i].strip()) if i < len(row) else ""
                      for field, i in columns.items()}
            values["billing_cycle"] = normalize_cycle(values["billing_cycle"])
            values["next_payment"] = normalize_date(values["next_payment"])
            records.append((reader.line_num, values))
    except csv.Error as error:
        raise CsvFormatError(f"Line {reader.line_num} could not be read ({error}).") from None

    if not records:
        raise CsvFormatError("The file has a header row but no subscriptions under it.")
    return records, ignored


# ============================================================
# Writing
# ============================================================
def guard(text: str) -> str:
    return "'" + text if text.startswith(_FORMULA_START) else text


def write_csv(rows: list[dict]) -> str:
    """rows of {column: value} -> CSV text (with a header row)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for row in rows:
        writer.writerow([guard(str(row.get(column) or "")) for column in COLUMNS])
    return out.getvalue()
