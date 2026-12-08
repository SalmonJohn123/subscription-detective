"""Sign in with Google + Gmail API scan, against a fake Google (no network)."""

import base64
import io
import json
import urllib.error
from datetime import date
from email import message_from_bytes, policy
from urllib.parse import parse_qs, urlsplit

import emails as E
import pytest
from conftest import csrf_from

from app.models import Subscription
from app.core.email_scan import SENDER_DOMAINS, registered_domain
from app.services import gmail_api
from app.services.gmail_api import GmailError, load_client
from app.services.mailbox import ScanThrottle

CALLBACK = "http://testserver/scan/google/callback"
CLIENT_SECRET = "test-client-secret-xyz"
TOKEN = "ya29.test-access-token"
INBOX = [E.NETFLIX_RECEIPT, E.SPOTIFY_RECEIPT, E.TRIAL, E.PROMOTION, E.SHIPPING, E.CANCELLED,
         b"From: friend@example.com\r\nSubject: Lunch?\r\nDate: Tue, 01 Dec 2026 10:00:00 +0000\r\n\r\nSee you"]


def http_error(url, code, message=""):
    body = json.dumps({"error": {"code": code, "message": message}}).encode() if message else b"{}"
    return urllib.error.HTTPError(url, code, "error", {}, io.BytesIO(body))


class FakeGoogle:
    """Answers like Google's token, revoke and Gmail endpoints. Records every call."""

    def __init__(self):
        self.calls = []
        self.scope = gmail_api.SCOPE
        self.gmail_status = 200
        self.fail_next = []          # (status, message) errors to give once each, then answer normally

    def __call__(self, method, url, *, data=None, token=None):
        self.calls.append((method, url, data, token))
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        if url == gmail_api.TOKEN_URL:
            if data["code"] != "good-code":
                raise http_error(url, 400)
            return {"access_token": TOKEN, "scope": self.scope, "token_type": "Bearer", "expires_in": 3599}
        if url == gmail_api.REVOKE_URL:
            return {}
        assert token == TOKEN
        if self.fail_next:
            raise http_error(url, *self.fail_next.pop(0))
        if self.gmail_status != 200:
            raise http_error(url, self.gmail_status, "Gmail API has not been used in project 123 before or it is disabled.")
        if parts.path.endswith("/messages"):
            # Gmail runs the search: whole subject words, or a known sender
            assert "subject:(" in query["q"][0] and "from:(" in query["q"][0]
            found = []
            for i, raw in enumerate(INBOX):
                message = message_from_bytes(raw, policy=policy.default)
                words = set(str(message["Subject"] or "").lower().split())
                if words & set(gmail_api.SUBJECT_WORDS) or registered_domain(str(message["From"])) in SENDER_DOMAINS:
                    found.append({"id": f"m{i}"})
            return {"messages": found[::-1]}                    # newest first, like Gmail
        raw = INBOX[int(parts.path.rsplit("/m", 1)[1])]
        if query["format"] == ["metadata"]:
            message = message_from_bytes(raw, policy=policy.default)
            headers = [{"name": name, "value": str(message[name])} for name in ("From", "Subject") if message[name]]
            return {"payload": {"headers": headers}}
        assert query["format"] == ["raw"]
        return {"raw": base64.urlsafe_b64encode(raw).decode().rstrip("=")}

    def urls(self, kind):
        return [c[1] for c in self.calls if kind in c[1]]


@pytest.fixture
def google(monkeypatch):
    fake = FakeGoogle()
    monkeypatch.setattr(gmail_api, "HTTP", fake)
    monkeypatch.setattr(gmail_api, "RETRY_SECONDS", 0)
    monkeypatch.setattr(gmail_api, "QUOTA_WAIT_SECONDS", 0)
    monkeypatch.setattr(gmail_api, "PACER", gmail_api._Pacer(10**12))
    return fake


def write_client(path, redirect=CALLBACK):
    path.write_text(json.dumps({"web": {"client_id": "test-id.apps.googleusercontent.com",
                                        "client_secret": CLIENT_SECRET, "redirect_uris": [redirect]}}))
    return path


@pytest.fixture
def google_ready(app, tmp_path):
    app.state.settings.google_client_file = write_client(tmp_path / "google_client.json")
    app.state.today = lambda: date(2026, 12, 6)


def start(client, days="30"):
    token = csrf_from(client.get("/scan").text)
    return client.post("/scan/google/start", data={"csrf_token": token, "days": days}, follow_redirects=False)


def sign_in(client):
    """Press "Sign in with Google" and return the state Google would send back."""
    response = start(client)
    assert response.status_code == 303
    return parse_qs(urlsplit(response.headers["location"]).query)["state"][0]


# ---------- The client file ----------
def test_load_client(tmp_path):
    assert load_client(None) is None
    assert load_client(tmp_path / "missing.json") is None
    (tmp_path / "bad.json").write_text("not json")
    assert load_client(tmp_path / "bad.json") is None
    (tmp_path / "empty.json").write_text('{"web": {}}')
    assert load_client(tmp_path / "empty.json") is None
    client = load_client(write_client(tmp_path / "ok.json"))
    assert client.client_id.endswith(".apps.googleusercontent.com")
    assert client.redirect_uris == (CALLBACK,)


def test_authorization_url_asks_only_for_read_only_gmail(tmp_path):
    client = load_client(write_client(tmp_path / "c.json"))
    url = gmail_api.authorization_url(client, CALLBACK, "state-123")
    params = parse_qs(urlsplit(url).query)
    assert url.startswith("https://accounts.google.com/")
    assert params["scope"] == ["https://www.googleapis.com/auth/gmail.readonly"]
    assert params["state"] == ["state-123"] and params["redirect_uri"] == [CALLBACK]
    assert params["access_type"] == ["online"] and params["response_type"] == ["code"]
    assert CLIENT_SECRET not in url


# ---------- Scan page ----------
def test_google_button_only_when_set_up(alice, app, tmp_path):
    assert "Sign in with Google" not in alice.get("/scan").text
    app.state.settings.google_client_file = write_client(tmp_path / "c.json")
    assert "Sign in with Google" in alice.get("/scan").text


def test_start_without_setup_explains(alice):
    response = start(alice)
    assert response.status_code == 400
    assert "not set up" in response.text


def test_start_from_an_unregistered_address(alice, app, tmp_path):
    app.state.settings.google_client_file = write_client(tmp_path / "c.json",
                                                         "http://127.0.0.1:8000/scan/google/callback")
    response = start(alice)
    assert response.status_code == 400
    assert "Open the app at http://127.0.0.1:8000" in response.text


# ---------- The whole sign-in ----------
def test_sign_in_scan_and_revoke(alice, google, google_ready, db_session):
    state = sign_in(alice)
    page = alice.get(f"/scan/google/callback?code=good-code&state={state}")
    assert page.status_code == 200
    assert "Gmail (signed in with Google)" in page.text
    for name in ("Netflix", "Spotify", "Duolingo", "Hulu"):
        assert name in page.text
    assert TOKEN not in page.text and CLIENT_SECRET not in page.text
    assert 'href="https://mail.google.com/mail/u/#search/rfc822msgid%3A' in page.text   # opens each email in Gmail

    token_call = next(c for c in google.calls if c[1] == gmail_api.TOKEN_URL)
    assert token_call[2]["redirect_uri"] == CALLBACK and token_call[2]["grant_type"] == "authorization_code"
    assert "after:" in parse_qs(urlsplit(google.urls("/messages?")[0]).query)["q"][0]
    raw_fetches = google.urls("format=raw")
    assert len(raw_fetches) == 5                          # not "Lunch?" or the shop order
    assert not google.urls("format=metadata")              # few matches: downloaded directly
    assert google.calls[-1][:3] == ("POST", gmail_api.REVOKE_URL, {"token": TOKEN})   # permission withdrawn
    assert db_session.query(Subscription).count() == 0    # nothing added until the user picks
    assert google.calls[0][1] == gmail_api.TOKEN_URL       # nothing else happened before the sign-in


def test_state_must_match_and_is_single_use(alice, google, google_ready):
    state = sign_in(alice)
    wrong = alice.get("/scan/google/callback?code=good-code&state=forged")
    assert wrong.status_code == 400 and "could not be verified" in wrong.text
    # the forged attempt used up the pending sign-in, so the real state no longer works either
    assert alice.get(f"/scan/google/callback?code=good-code&state={state}").status_code == 400
    assert google.calls == []                              # Google was never asked for a token


def test_callback_without_starting(alice, google, google_ready):
    response = alice.get("/scan/google/callback?code=good-code&state=anything")
    assert response.status_code == 400
    assert google.calls == []


def test_user_cancels_on_google(alice, google, google_ready):
    state = sign_in(alice)
    response = alice.get(f"/scan/google/callback?error=access_denied&state={state}")
    assert response.status_code == 400 and "cancelled" in response.text
    assert google.calls == []


def test_expired_code(alice, google, google_ready):
    state = sign_in(alice)
    response = alice.get(f"/scan/google/callback?code=old-code&state={state}")
    assert response.status_code == 400 and "expired" in response.text


def test_reading_email_not_ticked(alice, google, google_ready):
    google.scope = "openid"                                # user unticked the Gmail box on Google's page
    state = sign_in(alice)
    response = alice.get(f"/scan/google/callback?code=good-code&state={state}")
    assert response.status_code == 400 and "tick the box" in response.text
    assert google.calls[-1][1] == gmail_api.REVOKE_URL


def test_gmail_api_not_enabled(alice, google, google_ready):
    google.gmail_status = 403
    state = sign_in(alice)
    response = alice.get(f"/scan/google/callback?code=good-code&state={state}")
    assert response.status_code == 400 and "Gmail API is enabled" in response.text
    assert "Google says: Gmail API has not been used in project 123" in response.text   # Google's own reason
    assert google.calls[-1][1] == gmail_api.REVOKE_URL     # revoked even though the scan failed


def test_google_busy_is_retried_then_reported(google):
    google.gmail_status = 429
    with pytest.raises(GmailError, match="wait a minute"):
        gmail_api.fetch_recent(TOKEN, date(2026, 11, 6))
    assert len(google.calls) == 3                          # 1 try + 2 waits of half a minute


def test_sign_in_is_throttled(alice, app, google, google_ready):
    app.state.scan_throttle = ScanThrottle(limit=0)
    state = sign_in(alice)
    assert alice.get(f"/scan/google/callback?code=good-code&state={state}").status_code == 429
    assert google.calls == []


def test_google_pages_need_sign_in(client):
    assert client.post("/scan/google/start", follow_redirects=False).status_code == 303
    assert client.get("/scan/google/callback?code=x&state=y", follow_redirects=False).status_code == 303


QUOTA = "Quota exceeded for quota metric 'Total Query Cost' and limit 'Units per minute per user'"


def test_rate_limit_403_is_retried(google):
    google.fail_next = [(403, QUOTA), (403, QUOTA)]       # Google says "slow down" twice, then answers
    messages = gmail_api.fetch_recent(TOKEN, date(2026, 11, 6))
    assert "Your Netflix payment receipt" in {m.subject for m in messages}


def test_rate_limit_that_does_not_go_away(alice, google, google_ready):
    google.fail_next = [(403, QUOTA)] * 10
    state = sign_in(alice)
    response = alice.get(f"/scan/google/callback?code=good-code&state={state}")
    assert response.status_code == 400
    assert "wait a minute" in response.text and "did not allow" not in response.text
    assert google.calls[-1][1] == gmail_api.REVOKE_URL


def test_search_query():
    q = gmail_api.search_query(date(2026, 11, 6))
    assert q.startswith("after:1793923200 ")               # midnight UTC on Nov 6, 2026
    assert "-in:sent" in q and "subject:(subscription OR " in q and "netflix.com" in q


def test_pacer_spends_the_quota_evenly(monkeypatch):
    sleeps = []
    monkeypatch.setattr(gmail_api.time, "sleep", sleeps.append)
    pacer = gmail_api._Pacer(6000)                         # 6,000 units a minute = 100 a second
    pacer.wait(60)                                         # the first request goes at once
    pacer.wait(60)                                         # the next waits 60 units' worth: 0.6 s
    pacer.wait(0)                                          # free requests never wait
    assert len(sleeps) == 1 and sleeps[0] == pytest.approx(0.6, abs=0.05)


def test_a_scan_stays_under_the_per_minute_limit():
    # the most a scan can spend: every list page, every sender/subject check, every whole email
    pages = -(-gmail_api.MAX_LISTED // 100)
    worst = (pages * gmail_api.COST_LIST + gmail_api.MAX_LISTED * gmail_api.COST_HEADERS
             + gmail_api.MAX_FULL_EMAILS * gmail_api.COST_FULL)
    minutes = worst / gmail_api.UNITS_PER_MINUTE
    assert gmail_api.UNITS_PER_MINUTE < 6000               # Google's limit per user per minute
    assert minutes < 1.6                                   # even the worst case takes under ~1.5 minutes


def test_pick_emails_keeps_one_of_each_kind():
    heads = [("a", "Netflix <info@account.netflix.com>", "Your receipt #1234"),
             ("b", "Netflix <info@mailer.netflix.com>", "Your receipt #1199"),   # same kind, older
             ("c", "Netflix <info@account.netflix.com>", "Your plan is changing"),
             ("d", "service@paypal.com", "Receipt for your payment to Acme"),
             ("e", "service@paypal.com", "Receipt for your payment to Globex")]
    assert gmail_api.pick_emails(heads) == ["a", "c", "d", "e"]
    assert gmail_api.pick_emails(heads, limit=2) == ["a", "c"]


def test_many_matches_check_sender_and_subject_first(google, monkeypatch):
    monkeypatch.setattr(gmail_api, "MAX_FULL_EMAILS", 3)
    messages = gmail_api.fetch_recent(TOKEN, date(2026, 11, 6))
    assert len(google.urls("format=metadata")) == 5        # 5 matches > 3, so headers first
    assert len(google.urls("format=raw")) == 3 == len(messages)


# ============================================================
# Sign in with Google from the iPhone app
# ============================================================
def app_start(client, days=30):
    response = client.post("/api/scan/google/start", json={"days": days})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["callback_scheme"] == "subscriptiondetective"
    return parse_qs(urlsplit(data["auth_url"]).query)


def test_app_google_status(alice, app, tmp_path):
    assert alice.get("/api/scan/google").json() == {"ready": False, "redirect_uri": CALLBACK}
    app.state.settings.google_client_file = write_client(tmp_path / "google_client.json")
    assert alice.get("/api/scan/google").json()["ready"] is True


def test_app_sign_in_scan_and_revoke(alice, make_client, google, google_ready, db_session):
    query = app_start(alice, days=60)
    assert query["redirect_uri"] == [CALLBACK] and query["scope"] == [gmail_api.SCOPE]
    state = query["state"][0]

    # Google sends the sign-in browser back; it has no app cookies
    browser = make_client()
    back = browser.get(f"/scan/google/callback?code=good-code&state={state}", follow_redirects=False)
    assert back.status_code == 303
    assert back.headers["location"] == f"subscriptiondetective://gmail?state={state}"
    assert google.calls == []                              # nothing read yet

    response = alice.post("/api/scan/google/finish", json={"state": state})
    assert response.status_code == 200, response.text
    names = {s["name"] for s in response.json()["suggestions"]}
    assert {"Netflix", "Spotify", "Duolingo", "Hulu"} <= names
    assert response.json()["since"] == "2026-10-07"         # 60 days before Dec 6
    assert google.calls[-1][:3] == ("POST", gmail_api.REVOKE_URL, {"token": TOKEN})
    assert db_session.query(Subscription).count() == 0
    # the state works only once
    assert alice.post("/api/scan/google/finish", json={"state": state}).status_code == 400


def test_app_sign_in_belongs_to_the_user_who_started_it(alice, make_client, google, google_ready):
    state = app_start(alice)["state"][0]
    make_client().get(f"/scan/google/callback?code=good-code&state={state}", follow_redirects=False)
    bob = make_client()
    bob.post("/api/auth/register", json={"username": "bob", "password": "secret-pass-123"})
    assert bob.post("/api/scan/google/finish", json={"state": state}).status_code == 400
    assert google.calls == []
    assert alice.post("/api/scan/google/finish", json={"state": state}).status_code == 200   # still alice's


def test_app_sign_in_cancelled_on_google(alice, make_client, google, google_ready):
    state = app_start(alice)["state"][0]
    back = make_client().get(f"/scan/google/callback?error=access_denied&state={state}", follow_redirects=False)
    assert back.headers["location"].startswith("subscriptiondetective://gmail?")
    response = alice.post("/api/scan/google/finish", json={"state": state})
    assert response.status_code == 400 and "cancelled" in response.json()["detail"]
    assert google.calls == []


def test_app_sign_in_needs_google_back_first(alice, google, google_ready):
    state = app_start(alice)["state"][0]
    assert alice.post("/api/scan/google/finish", json={"state": state}).status_code == 400
    assert alice.post("/api/scan/google/finish", json={"state": "made-up"}).status_code == 400


def test_app_sign_in_not_set_up_or_signed_out(alice, client, make_client):
    response = alice.post("/api/scan/google/start", json={"days": 30})
    assert response.status_code == 400 and "google_client.json" in response.json()["detail"]
    assert make_client().post("/api/scan/google/start", json={"days": 30}).status_code == 401


def test_unknown_state_in_callback_still_needs_web_sign_in(make_client, google_ready):
    response = make_client().get("/scan/google/callback?code=good-code&state=whatever", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].startswith("/login")
