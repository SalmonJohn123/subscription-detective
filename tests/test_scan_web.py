"""Mailbox reading (with a fake IMAP server), the scan API, and the scan pages."""

import imaplib
import re
from datetime import date

import emails as E
import pytest
from conftest import api_register, csrf_from

from app.models import Subscription, User
from app.services import mailbox
from app.services.mailbox import MailboxError, ScanThrottle, fetch_recent

GOOD_PASSWORD = "abcd efgh ijkl mnop"
INBOX = [E.NETFLIX_RECEIPT, E.SPOTIFY_RECEIPT, E.TRIAL, E.PROMOTION, E.SHIPPING, E.CANCELLED,
         b"From: friend@example.com\r\nSubject: Lunch?\r\nDate: Tue, 01 Dec 2026 10:00:00 +0000\r\n\r\nSee you"]


class FakeIMAP:
    """Pretends to be an IMAP server holding INBOX. Records what the app asks for."""
    instances = []

    def __init__(self, host, port, ssl_context=None, timeout=None):
        self.host, self.port, self.commands = host, port, []
        FakeIMAP.instances.append(self)

    def login(self, user, password):
        self.commands.append(("login", user))
        if password != GOOD_PASSWORD:
            raise imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials")
        return "OK", [b"Logged in"]

    def select(self, mailbox, readonly=False):
        self.commands.append(("select", mailbox, readonly))
        return "OK", [str(len(INBOX)).encode()]

    def search(self, charset, *criteria):
        self.commands.append(("search", criteria))
        return "OK", [" ".join(str(i + 1) for i in range(len(INBOX))).encode()]

    def fetch(self, ids, spec):
        self.commands.append(("fetch", spec))
        out = []
        for msg_id in ids.split(b","):
            raw = INBOX[int(msg_id) - 1]
            if "HEADER.FIELDS" in spec:
                headers = b"\r\n".join(line for line in raw.split(b"\r\n\r\n")[0].split(b"\r\n")
                                       if line.lower().startswith((b"from:", b"subject:")))
                out += [(msg_id + b" (BODY[HEADER.FIELDS (FROM SUBJECT)] {%d}" % len(headers), headers), b")"]
            else:
                out += [(msg_id + b" (BODY[]<0> {%d}" % len(raw), raw), b")"]
        return "OK", out

    def logout(self):
        self.commands.append(("logout",))


@pytest.fixture
def fake_imap(monkeypatch):
    FakeIMAP.instances = []
    monkeypatch.setattr(mailbox, "IMAP_FACTORY", FakeIMAP)
    return FakeIMAP


# ---------- Reading a mailbox ----------
def test_fetch_reads_inbox_read_only_and_downloads_only_relevant_emails(fake_imap):
    messages = fetch_recent("gmail", "me@gmail.com", GOOD_PASSWORD, since=date(2026, 11, 6))
    conn = fake_imap.instances[0]
    assert (conn.host, conn.port) == ("imap.gmail.com", 993)
    assert ("select", "INBOX", True) in conn.commands                    # read-only
    assert ("search", ("SINCE", "06-Nov-2026")) in conn.commands
    fetches = [c[1] for c in conn.commands if c[0] == "fetch"]
    assert all("PEEK" in spec for spec in fetches)                        # never marks emails as read
    assert conn.commands[-1] == ("logout",)
    subjects = {m.subject for m in messages}
    assert "Lunch?" not in subjects                                       # skipped after the header check
    assert "Your Netflix payment receipt" in subjects


def test_wrong_password_gives_a_helpful_error_without_the_password(fake_imap):
    with pytest.raises(MailboxError) as error:
        fetch_recent("gmail", "me@gmail.com", "my-real-password", since=date(2026, 11, 6))
    assert "app password" in str(error.value)
    assert "my-real-password" not in str(error.value)
    assert fake_imap.instances[0].commands[-1] == ("logout",)


def test_connection_problem(monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("network down")
    monkeypatch.setattr(mailbox, "IMAP_FACTORY", refuse)
    with pytest.raises(MailboxError, match="Could not connect to Gmail"):
        fetch_recent("gmail", "me@gmail.com", GOOD_PASSWORD, since=date(2026, 11, 6))


def test_only_listed_providers(fake_imap):
    with pytest.raises(MailboxError, match="Unknown"):
        fetch_recent("evil.example.com", "me@x.com", GOOD_PASSWORD, since=date(2026, 11, 6))
    assert fake_imap.instances == []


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
    assert client.post("/api/scan/mailbox", json={}).status_code == 401
    assert client.post("/api/scan/upload", files={"files": ("a.eml", E.TRIAL)}).status_code == 401


def test_mailbox_scan_api(alice, fake_imap, scan_day, db_session):
    alice.post("/api/subscriptions", json={"name": "Spotify", "cost": "10.99", "billing_cycle": "monthly",
                                           "next_payment": "2026-12-20"})
    response = alice.post("/api/scan/mailbox", json={"provider": "gmail", "email": "me@gmail.com",
                                                     "app_password": GOOD_PASSWORD})
    assert response.status_code == 200
    data = response.json()
    by_name = {s["name"]: s for s in data["suggestions"]}
    assert set(by_name) == {"Netflix", "Spotify", "Duolingo", "Hulu"}
    assert by_name["Netflix"]["status"] == "new" and by_name["Netflix"]["cost"] == "15.49"
    assert by_name["Netflix"]["category"] == "Entertainment"
    assert by_name["Spotify"]["status"] == "tracked"
    assert "Your list says $10.99; the latest email says $11.99." == by_name["Spotify"]["note"]
    assert by_name["Hulu"]["status"] == "cancelled"
    assert by_name["Duolingo"]["kind"] == "trial"
    # every email can be opened: in Gmail (the signed-in account) or in Apple Mail
    evidence = by_name["Netflix"]["emails"][0]
    assert evidence["message_id"].endswith("@mail.example.com")
    assert evidence["link"].startswith("https://mail.google.com/mail/u/?authuser=me%40gmail.com#search/rfc822msgid%3A")
    assert evidence["mail_app_link"] == "message://%3C" + evidence["message_id"].replace("@", "%40") + "%3E"
    assert GOOD_PASSWORD not in response.text
    # nothing was added, and the password was not stored anywhere
    assert db_session.query(Subscription).count() == 1
    assert GOOD_PASSWORD not in repr([u.__dict__ for u in db_session.query(User).all()])


def test_mailbox_scan_api_errors(alice, fake_imap):
    body = {"provider": "gmail", "email": "me@gmail.com", "app_password": "wrong"}
    response = alice.post("/api/scan/mailbox", json=body)
    assert response.status_code == 400 and "app password" in response.json()["detail"]
    assert alice.post("/api/scan/mailbox", json={**body, "provider": "hotmail"}).status_code == 422
    assert alice.post("/api/scan/mailbox", json={**body, "days": 500}).status_code == 422


def test_mailbox_scan_is_throttled(alice, fake_imap, app):
    app.state.scan_throttle = ScanThrottle(limit=2)
    body = {"provider": "gmail", "email": "me@gmail.com", "app_password": "wrong"}
    assert [alice.post("/api/scan/mailbox", json=body).status_code for _ in range(3)] == [400, 400, 429]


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


def test_web_mailbox_scan_then_add_selected(alice, fake_imap, scan_day):
    token = csrf_from(alice.get("/scan").text)
    page = alice.post("/scan/mailbox", data={"csrf_token": token, "provider": "gmail", "email": "me@gmail.com",
                                             "app_password": GOOD_PASSWORD, "days": "30"})
    assert page.status_code == 200
    assert "What we found" in page.text
    assert GOOD_PASSWORD not in page.text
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


def test_web_mailbox_scan_error_keeps_email_but_not_password(alice, fake_imap):
    token = csrf_from(alice.get("/scan").text)
    page = alice.post("/scan/mailbox", data={"csrf_token": token, "provider": "yahoo", "email": "me@yahoo.com",
                                             "app_password": "wrong-secret", "days": "30"})
    assert page.status_code == 400
    assert "Yahoo Mail did not accept the sign-in" in page.text
    assert 'value="me@yahoo.com"' in page.text
    assert "wrong-secret" not in page.text


def test_web_upload_scan(alice, scan_day):
    token = csrf_from(alice.get("/scan").text)
    page = alice.post("/scan/upload", data={"csrf_token": token, "days": "30"},
                      files=[("files", ("a.eml", E.SPOTIFY_RECEIPT, "message/rfc822")),
                             ("files", ("b.eml", E.PAYPAL_RECEIPT, "message/rfc822"))])
    assert page.status_code == 200
    assert 'value="Spotify"' in page.text and 'value="Acme Cloud Storage"' in page.text
    assert "estimated" in page.text                                       # PayPal email had no renewal date
    assert "mail.google.com" not in page.text                             # files have no webmail to link to


def test_web_mailbox_results_link_to_each_email(alice, fake_imap, scan_day):
    token = csrf_from(alice.get("/scan").text)
    page = alice.post("/scan/mailbox", data={"csrf_token": token, "provider": "gmail", "email": "me@gmail.com",
                                             "app_password": GOOD_PASSWORD, "days": "30"})
    assert page.status_code == 200
    assert re.search(r'<a href="https://mail.google.com/mail/u/\?authuser=me%40gmail.com#search/rfc822msgid%3A'
                     r'[^"]+" target="_blank" rel="noopener noreferrer">Your Netflix payment receipt</a>', page.text)


def test_other_providers_have_no_webmail_link(fake_imap):
    messages = fetch_recent("yahoo", "me@yahoo.com", GOOD_PASSWORD, since=date(2026, 11, 6))
    assert messages and all(m.message_id and not m.link for m in messages)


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


def test_scan_forms_require_csrf(alice, fake_imap):
    assert alice.post("/scan/mailbox", data={"provider": "gmail", "email": "a@b.c",
                                             "app_password": GOOD_PASSWORD}).status_code == 400
    assert fake_imap.instances == []                                      # never even connected
    assert alice.post("/scan/add", data={"count": "1", "add_0": "1", "name_0": "X"}).status_code == 400
