"""The scan API (file upload, for developers), the scan pages, and the scan throttle."""

import re
from datetime import date

import emails as E
import pytest
from conftest import api_register, csrf_from, scan_emails

from app.models import Subscription
from app.services.throttle import ScanThrottle

# What a test inbox holds: subscriptions, a trial, a promotion, a shipping email, a cancellation, a friend
INBOX = [E.NETFLIX_RECEIPT, E.SPOTIFY_RECEIPT, E.TRIAL, E.PROMOTION, E.SHIPPING, E.CANCELLED,
         b"From: friend@example.com\r\nSubject: Lunch?\r\nDate: Tue, 01 Dec 2026 10:00:00 +0000\r\n\r\nSee you"]
INBOX_FILES = [("files", (f"{i}.eml", raw, "message/rfc822")) for i, raw in enumerate(INBOX)]


def test_throttle():
    throttle = ScanThrottle(limit=2, window=600)
    assert throttle.allow(1) and throttle.allow(1)
    assert not throttle.allow(1)
    assert throttle.allow(2)                                              # per user


# ---------- API ----------
@pytest.fixture
def scan_day(app):
    app.state.today = lambda: date(2026, 12, 6)


def test_scan_endpoints_require_sign_in(client):
    assert client.post("/api/scan/upload", files={"files": ("a.eml", E.TRIAL)}).status_code == 401


def test_app_password_scan_is_gone(alice):
    assert alice.post("/api/scan/mailbox", json={}).status_code == 404
    assert alice.post("/scan/mailbox", data={}).status_code in (404, 405)
    page = alice.get("/scan").text
    assert "app password" not in page.lower() and 'type="password"' not in page


def test_upload_scan_api_compares_with_your_list(alice, scan_day, db_session):
    alice.post("/api/subscriptions", json={"name": "Spotify", "cost": "10.99", "billing_cycle": "monthly",
                                           "next_payment": "2026-12-20"})
    response = alice.post("/api/scan/upload", files=INBOX_FILES)
    assert response.status_code == 200
    by_name = {s["name"]: s for s in response.json()["suggestions"]}
    assert set(by_name) == {"Netflix", "Spotify", "Duolingo", "Hulu"}
    assert by_name["Netflix"]["status"] == "new" and by_name["Netflix"]["cost"] == "15.49"
    assert by_name["Netflix"]["category"] == "Entertainment"
    assert by_name["Spotify"]["status"] == "tracked"
    assert "Your list says $10.99; the latest email says $11.99." == by_name["Spotify"]["note"]
    assert by_name["Hulu"]["status"] == "cancelled"
    assert by_name["Duolingo"]["kind"] == "trial"
    assert db_session.query(Subscription).count() == 1                    # nothing added


def test_upload_scan_api(alice, scan_day):
    files = [("files", ("netflix.eml", E.NETFLIX_RECEIPT, "message/rfc822")),
             ("files", ("export.mbox", b"From x\n" + E.CHINESE + b"\nFrom y\n" + E.SHIPPING, "application/mbox"))]
    data = alice.post("/api/scan/upload", files=files).json()
    assert data["emails_checked"] == 3
    assert [s["name"] for s in data["suggestions"]] == ["Netflix", "网易云音乐"]
    assert data["suggestions"][1]["currency"] == "CNY"
    assert "CNY" in data["suggestions"][1]["note"]

    bad = alice.post("/api/scan/upload", files={"files": ("x.eml", b"nonsense")})
    assert bad.status_code == 422


def test_users_only_see_their_own_list_in_results(alice, make_client, scan_day):
    alice.post("/api/subscriptions", json={"name": "Netflix", "cost": "15.49", "billing_cycle": "monthly",
                                           "next_payment": "2026-12-15"})
    bob = make_client()
    api_register(bob, "bob")
    data = bob.post("/api/scan/upload", files={"files": ("n.eml", E.NETFLIX_RECEIPT)}).json()
    assert data["suggestions"][0]["status"] == "new"


# ---------- Web pages ----------
def test_scan_page_needs_sign_in(client):
    assert client.get("/scan", follow_redirects=False).status_code == 303


def test_web_scan_then_add_selected(alice, scan_day, monkeypatch):
    page = scan_emails(alice, monkeypatch, *INBOX)
    assert page.status_code == 200
    assert "What we found" in page.text
    assert re.search(r'value="1" checked\s+aria-label="Add Netflix"', page.text)       # ticked
    assert re.search(r'value="1" \s+aria-label="Add Duolingo"', page.text)             # trial: not ticked

    # Submit what the browser would: every input on the review form
    form = dict(re.findall(r'name="((?:csrf_token|count|(?:name|cost|category|notes|next_payment)_\d+))" value="([^"]*)"',
                           page.text))
    for i, cycle in re.findall(r'name="billing_cycle_(\d+)".*?<option value="(\w+)" selected', page.text, re.S):
        form[f"billing_cycle_{i}"] = cycle
    form.update({f"add_{i}": "1" for i in re.findall(r'name="add_(\d+)" value="1" checked', page.text)})
    response = alice.post("/scan/add", data=form, follow_redirects=False)
    assert response.status_code == 303

    listing = alice.get("/subscriptions").text
    # Netflix and Spotify were ticked; the Duolingo free trial was listed but not ticked
    assert "Added 2 subscriptions from your email: Netflix, Spotify." in listing
    netflix = alice.get("/api/subscriptions").json()[0]
    assert (netflix["name"], netflix["cost"], netflix["next_payment"]) == ("Netflix", "15.49", "2026-12-15")
    assert netflix["notes"] == "Found by email scan"


def test_scan_page_has_no_upload_form(alice):
    page = alice.get("/scan").text
    assert 'type="file"' not in page and "/scan/upload" not in page
    assert alice.post("/scan/upload").status_code in (404, 405)


def test_web_scan_reads_paypal_receipts(alice, scan_day, monkeypatch):
    page = scan_emails(alice, monkeypatch, E.SPOTIFY_RECEIPT, E.PAYPAL_RECEIPT)
    assert page.status_code == 200
    assert 'value="Spotify"' in page.text and 'value="Acme Cloud Storage"' in page.text
    assert "estimated" in page.text                                       # PayPal email had no renewal date


def test_add_reports_bad_rows(alice):
    token = csrf_from(alice.get("/scan").text)
    form = {"csrf_token": token, "count": "2",
            "add_0": "1", "name_0": "Good One", "cost_0": "5", "billing_cycle_0": "monthly",
            "category_0": "", "next_payment_0": "2026-12-20", "notes_0": "",
            "add_1": "1", "name_1": "Bad One", "cost_1": "", "billing_cycle_1": "monthly",
            "category_1": "", "next_payment_1": "2026-12-20", "notes_1": ""}
    alice.post("/scan/add", data=form, follow_redirects=False)
    page = alice.get("/subscriptions").text
    assert "Added 1 subscription from your email: Good One." in page
    assert "Not added: Bad One: Cost must be a number, e.g. 12.99." in page


def test_scan_forms_require_csrf(alice):
    assert alice.post("/scan/google/start", data={"days": "30"}).status_code == 400
    assert alice.post("/scan/add", data={"count": "1", "add_0": "1", "name_0": "X"}).status_code == 400
