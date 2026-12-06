"""CSV export / import through the API and the web pages."""

import re

from conftest import api_register, csrf_from

from app.models import User
from app.services.subscriptions import add_sample_subscriptions

CSV_TEXT = ("name,cost,billing_cycle,category,next_payment,notes\n"
            "Spotify,11.99,monthly,,2026-12-20,\n"
            "Broken,abc,monthly,,2026-12-20,\n")


def load_samples(db_session, username="alice"):
    add_sample_subscriptions(db_session, db_session.query(User).filter_by(username=username).one())


def upload(client, text, **params):
    files = {"file": ("subs.csv", text.encode("utf-8"), "text/csv")}
    return client.post("/api/import", files=files, params=params)


# ---------- API ----------
def test_endpoints_require_sign_in(client):
    assert client.get("/api/export.csv").status_code == 401
    assert upload(client, CSV_TEXT).status_code == 401


def test_export_api(alice, db_session):
    load_samples(db_session)
    response = alice.get("/api/export.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert 'filename="subscriptions-2026-12-01.csv"' in response.headers["content-disposition"]
    assert response.content.startswith(b"\xef\xbb\xbf")             # BOM so Excel reads UTF-8
    lines = response.text.lstrip("﻿").splitlines()
    assert len(lines) == 7 and lines[1].startswith("CloudDrive Pro,120.00,yearly,Software,2026-12-08")


def test_import_api_dry_run_then_apply(alice):
    preview = upload(alice, CSV_TEXT)                                 # dry_run defaults to true
    assert preview.status_code == 200
    data = preview.json()
    assert data["applied"] is False
    assert data["counts"] == {"new": 1, "update": 0, "skip": 0, "error": 1}
    assert data["rows"][0] == {"line": 2, "status": "new", "name": "Spotify", "category": "Music", "errors": {}}
    assert "cost" in data["rows"][1]["errors"]
    assert alice.get("/api/subscriptions").json() == []

    applied = upload(alice, CSV_TEXT, dry_run="false").json()
    assert applied["applied"] is True
    assert [s["name"] for s in alice.get("/api/subscriptions").json()] == ["Spotify"]


def test_import_api_rejects_bad_files(alice):
    assert upload(alice, "hello world").status_code == 422
    assert "Missing column" in upload(alice, "hello world").json()["detail"]
    assert upload(alice, CSV_TEXT, mode="replace").status_code == 422
    big = "name,cost,billing_cycle,next_payment\n" + "x" * 1_000_001
    assert "too large" in upload(alice, big).json()["detail"]


def test_import_only_touches_your_own_account(alice, make_client, db_session):
    load_samples(db_session)
    bob = make_client()
    api_register(bob, "bob")
    text = "name,cost,billing_cycle,next_payment\nStreamBox,99,monthly,2026-12-20\n"
    data = upload(bob, text, mode="update", dry_run="false").json()
    assert data["rows"][0]["status"] == "new"                        # Alice's StreamBox is invisible to Bob
    alice_streambox = next(s for s in alice.get("/api/subscriptions").json() if s["name"] == "StreamBox")
    assert alice_streambox["cost"] == "12.00"


# ---------- Web pages ----------
def web_preview(client, text, mode="skip"):
    token = csrf_from(client.get("/import").text)
    files = {"file": ("my subs.csv", text.encode("utf-8"), "text/csv")}
    return client.post("/import/preview", data={"csrf_token": token, "mode": mode}, files=files)


def test_import_pages_need_sign_in(client):
    for url in ("/import", "/import/template.csv", "/subscriptions/export.csv"):
        assert client.get(url, follow_redirects=False).status_code == 303, url


def test_web_preview_then_confirm(alice):
    page = web_preview(alice, CSV_TEXT)
    assert page.status_code == 200
    assert "nothing has been saved yet" in page.text
    assert "Import 1 subscription" in page.text
    counts = re.findall(r'<span class="stat-value">([^<]*)</span>', page.text)
    assert counts == ["1", "0", "0", "1"]                             # added, updated, skipped, errors
    assert "Music" in page.text and "(detected)" in page.text
    assert "cost: Cost must be a number" in page.text
    assert alice.get("/api/subscriptions").json() == []               # still nothing saved

    # the confirm form carries the same text back
    token = csrf_from(page.text)
    csv_text = re.search(r'<textarea name="csv_text" hidden>(.*?)</textarea>', page.text, re.S).group(1)
    response = alice.post("/import/confirm", data={"csrf_token": token, "mode": "skip", "csv_text": csv_text},
                          follow_redirects=False)
    assert response.status_code == 303
    assert "Import finished: 1 added, 1 row with errors left out." in alice.get("/subscriptions").text
    assert [s["name"] for s in alice.get("/api/subscriptions").json()] == ["Spotify"]


def test_web_preview_errors(alice):
    page = web_preview(alice, "not,a,subscription,file\n1,2,3,4\n")
    assert page.status_code == 400
    assert "Missing column(s)" in page.text

    token = csrf_from(alice.get("/import").text)
    no_file = alice.post("/import/preview", data={"csrf_token": token, "mode": "skip"},
                         files={"file": ("", b"", "text/csv")})
    assert no_file.status_code == 400
    assert "Please choose a CSV file" in no_file.text


def test_web_import_requires_csrf(alice):
    files = {"file": ("s.csv", CSV_TEXT.encode(), "text/csv")}
    assert alice.post("/import/preview", data={"mode": "skip"}, files=files).status_code == 400
    assert alice.post("/import/confirm", data={"csv_text": CSV_TEXT}).status_code == 400
    assert alice.get("/api/subscriptions").json() == []


def test_web_downloads(alice, db_session):
    load_samples(db_session)
    export = alice.get("/subscriptions/export.csv")
    assert export.status_code == 200 and "StreamBox" in export.text
    template = alice.get("/import/template.csv")
    assert template.status_code == 200 and "Netflix" in template.text
    assert "Export CSV" in alice.get("/subscriptions").text
