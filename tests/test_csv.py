"""CSV reading/writing rules and the import service (no web server needed)."""

import csv
import io
from decimal import Decimal

import pytest
from conftest import TODAY

from app.core.csv_format import (MAX_ROWS, CsvFormatError, decode, normalize_cycle, normalize_date,
                                 read_records, write_csv)
from app.models import User
from app.services.csv_transfer import TEMPLATE_CSV, export_csv, import_csv
from app.services.subscriptions import add_sample_subscriptions, list_subscriptions
from app.services.users import create_user

HEADER = "name,cost,billing_cycle,category,next_payment,notes\n"


# ---------- Reading ----------
def test_read_basic_file():
    records, ignored = read_records(HEADER + "Netflix,15.49,monthly,,2026-12-15,family\n")
    assert ignored == []
    assert records == [(2, {"name": "Netflix", "cost": "15.49", "billing_cycle": "monthly",
                            "category": "", "next_payment": "2026-12-15", "notes": "family"})]


def test_flexible_headers_order_and_extra_columns():
    text = "Next Billing Date;Price;Service;Frequency;Payment method\n12/15/2026;$15.49;Netflix;Month;Visa\n"
    records, ignored = read_records(text)
    assert ignored == ["Payment method"]
    assert records[0][1] == {"name": "Netflix", "cost": "$15.49", "billing_cycle": "monthly",
                             "next_payment": "2026-12-15"}


def test_chinese_headers_and_values():
    text = "名称,价格,周期,下次付款,备注\n网易云音乐,15,每月,2026/12/5,学生价\n"
    values = read_records(text)[0][0][1]
    assert values == {"name": "网易云音乐", "cost": "15", "billing_cycle": "monthly",
                      "next_payment": "2026-12-05", "notes": "学生价"}


def test_tab_separated_and_blank_lines_and_quoted_commas():
    text = 'name\tcost\tcycle\tdate\n\n"Big, Co"\t5\tyearly\t2027-01-31\n\n'
    records, _ = read_records(text)
    assert len(records) == 1
    assert records[0][1]["name"] == "Big, Co"


@pytest.mark.parametrize("text, expected", [
    ("2026-12-15", "2026-12-15"), ("2026-1-5", "2026-01-05"), ("2026/12/15", "2026-12-15"),
    ("12/15/2026", "2026-12-15"), ("1/5/2026", "2026-01-05"), ("2026-12-15 00:00:00", "2026-12-15"),
    ("2026-02-30", "2026-02-30"),            # impossible date: left as is for validation to report
    ("next week", "next week"),
])
def test_normalize_date(text, expected):
    assert normalize_date(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("Monthly", "monthly"), ("annual", "yearly"), ("per  month", "monthly"), ("每年", "yearly"),
    ("quarter", "quarterly"), ("daily", "daily"),
])
def test_normalize_cycle(text, expected):
    assert normalize_cycle(text) == expected


@pytest.mark.parametrize("text, message", [
    ("", "empty"),
    ("name,cost\nNetflix,5\n", "Missing column(s): billing_cycle, next_payment"),
    ("name,title,cost,cycle,date\n", "Two columns"),
    (HEADER, "no subscriptions"),
])
def test_unusable_files(text, message):
    with pytest.raises(CsvFormatError, match=message.replace("(", r"\(").replace(")", r"\)")):
        read_records(text)


def test_row_limit():
    text = HEADER + "x,1,monthly,,2026-12-15,\n" * (MAX_ROWS + 1)
    with pytest.raises(CsvFormatError, match="Too many rows"):
        read_records(text)


def test_decode_handles_excel_bom_and_windows_encoding():
    assert decode("﻿name".encode("utf-8")) == "name"           # BOM removed
    assert decode("Café".encode("cp1252")) == "Café"
    with pytest.raises(CsvFormatError, match="too large"):
        decode(b"x" * 1_000_001)


# ---------- Writing ----------
def test_write_guards_formulas_and_round_trips():
    rows = [{"name": "=HYPERLINK(1)", "cost": "1.00", "billing_cycle": "monthly",
             "category": "Other", "next_payment": "2026-12-15", "notes": "-careful, it has a comma"}]
    text = write_csv(rows)
    cells = list(csv.reader(io.StringIO(text)))[1]
    assert cells[0] == "'=HYPERLINK(1)"                 # Excel will show it as text, not run it
    assert cells[5] == "'-careful, it has a comma"
    values = read_records(text)[0][0][1]
    assert values["name"] == "=HYPERLINK(1)"            # the guard is removed again on import
    assert values["notes"] == "-careful, it has a comma"


def test_template_is_importable():
    records, ignored = read_records(TEMPLATE_CSV)
    assert len(records) == 2 and ignored == []


# ---------- Import service ----------
@pytest.fixture
def user(db_session):
    return create_user(db_session, "carol", "secret-pass-123")


def test_preview_changes_nothing(db_session, user):
    text = HEADER + "Spotify,11.99,monthly,,2026-12-20,\nTeam Chat,8,monthly,productivity,2026-12-20,\n"
    report = import_csv(db_session, user, text)
    assert not report.applied
    assert report.counts == {"new": 2, "update": 0, "skip": 0, "error": 0}
    assert [r.category for r in report.rows] == ["Music", "Software"]     # detected / normalized
    assert list_subscriptions(db_session, user) == []


def test_apply_adds_valid_rows_and_leaves_out_errors(db_session, user):
    text = (HEADER
            + "Spotify,11.99,monthly,,2026-12-20,student\n"
            + "Broken,abc,fortnightly,,2026-02-30,\n"
            + "spotify,9.99,monthly,,2026-12-21,\n")              # same name again in the file
    report = import_csv(db_session, user, text, dry_run=False)
    assert report.applied
    assert [(r.line, r.status) for r in report.rows] == [(2, "new"), (3, "error"), (4, "error")]
    assert set(report.rows[1].errors) == {"cost", "billing_cycle", "next_payment"}
    assert report.rows[2].errors["name"] == "Same name as line 2 of this file."
    subs = list_subscriptions(db_session, user)
    assert [(s.name, s.category, s.notes) for s in subs] == [("Spotify", "Music", "student")]


def test_existing_names_skip_or_update(db_session, user):
    add_sample_subscriptions(db_session, user)
    text = HEADER + "STREAMBOX,13.00,monthly,,2027-01-01,\nNew One,2,weekly,,2026-12-10,\n"

    skipped = import_csv(db_session, user, text, mode="skip", dry_run=False)
    assert [r.status for r in skipped.rows] == ["skip", "new"]
    streambox = next(s for s in list_subscriptions(db_session, user) if s.name == "StreamBox")
    assert str(streambox.cost) == "12.00"

    text = HEADER + "STREAMBOX,13.00,monthly,,2027-01-01,\n"
    updated = import_csv(db_session, user, text, mode="update", dry_run=False)
    assert [r.status for r in updated.rows] == ["update"]
    db_session.refresh(streambox)
    assert str(streambox.cost) == "13.00"
    assert streambox.category == "Entertainment"        # empty category in the file keeps the old one
    assert streambox.name == "STREAMBOX"


def test_file_error_is_reported_not_raised(db_session, user):
    report = import_csv(db_session, user, "just some text")
    assert report.file_error and "Missing column" in report.file_error


def test_export_then_import_into_another_account(db_session, user):
    add_sample_subscriptions(db_session, user)
    text = export_csv(db_session, user, TODAY)
    assert text.splitlines()[0] == "name,cost,billing_cycle,category,next_payment,notes"
    assert "GymPass,45.50,monthly,Health,2026-12-29," in text    # the next payment still to come

    other = create_user(db_session, "dave", "secret-pass-123")
    report = import_csv(db_session, other, text, dry_run=False)
    assert report.counts["new"] == 6
    copied = {s.name: (s.cost, s.billing_cycle, s.category) for s in list_subscriptions(db_session, other)}
    original = {s.name: (s.cost, s.billing_cycle, s.category) for s in list_subscriptions(db_session, user)}
    assert copied == original


def test_unknown_mode_is_rejected(db_session, user):
    with pytest.raises(ValueError):
        import_csv(db_session, user, HEADER, mode="replace")


def test_decimal_commas_in_a_semicolon_file(db_session, user):
    """Excel in many countries saves "15,49" with ; between columns: that is $15.49, not $1,549."""
    text = "名称;价格;周期;下次扣款\nNetflix;15,49;每月;12/15/2026\nCloud;1.199,00;yearly;2027-01-10\n"
    report = import_csv(db_session, user, text, dry_run=False)
    assert report.counts["new"] == 2
    costs = {s.name: s.cost for s in list_subscriptions(db_session, user)}
    assert costs == {"Netflix": Decimal("15.49"), "Cloud": Decimal("1199.00")}
