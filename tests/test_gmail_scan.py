"""Sign in with Google + Gmail API scan, against a fake Google (no network)."""

import base64
import functools
import io
import json
import re
import urllib.error
from datetime import date, timedelta
from email import message_from_bytes, policy
from email.utils import parseaddr, parsedate_to_datetime
from urllib.parse import parse_qs, urlsplit

import emails as E
import pytest
from conftest import csrf_from
from emails import make_email

from app.core.email_scan import registered_domain
from app.models import Subscription
from app.services import gmail_api
from app.services.gmail_api import GmailError, load_client
from app.services.throttle import ScanThrottle
from app.services.scan_jobs import ScanJobs

CALLBACK = "http://testserver/scan/google/callback"
CLIENT_SECRET = "test-client-secret-xyz"
TOKEN = "ya29.test-access-token"
INBOX = [E.NETFLIX_RECEIPT, E.SPOTIFY_RECEIPT, E.TRIAL, E.PROMOTION, E.SHIPPING, E.CANCELLED,
         b"From: friend@example.com\r\nSubject: Lunch?\r\nDate: Tue, 01 Dec 2026 10:00:00 +0000\r\n\r\nSee you"]
PROMOTIONS_TAB = [E.PROMOTION]          # where Gmail's own sorting puts the ad


def http_error(url, code, message=""):
    body = json.dumps({"error": {"code": code, "message": message}}).encode() if message else b"{}"
    return urllib.error.HTTPError(url, code, "error", {}, io.BytesIO(body))


class FakeGoogle:
    """Answers like Google's token, revoke and Gmail endpoints. Records every call."""

    def __init__(self):
        self.calls = []
        self.inbox = list(INBOX)
        self.promotions = list(PROMOTIONS_TAB)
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
            return self.search(query)
        raw = self.inbox[int(parts.path.rsplit("/m", 1)[1])]
        if query["format"] == ["metadata"]:
            message = message_from_bytes(raw, policy=policy.default)
            headers = [{"name": name, "value": str(message[name])} for name in ("From", "Subject") if message[name]]
            return {"payload": {"headers": headers}}
        assert query["format"] == ["raw"]
        return {"raw": base64.urlsafe_b64encode(raw).decode().rstrip("=")}

    def search(self, query):
        """Gmail runs the search: whole words (in the subject, or anywhere when the query has no
        "subject:"), dates, senders, in or outside Promotions."""
        q = query["q"][0]
        in_subject = "subject:(" in q
        any_words = not in_subject and "(subscription OR " not in q      # a service's "newest emails" search
        after = int(re.search(r"after:(\d+)", q).group(1))
        before = re.search(r"before:(\d+)", q)
        senders = re.search(r"(?<!-)from:\(([^)]*)\)", q)
        excluded = re.search(r"-from:\(([^)]*)\)", q)
        promotions_tab = "-category:promotions" not in q
        found = []
        for i, raw in enumerate(self.inbox):
            sent, subject, text, domain = self._facts(raw)
            where, wanted = (subject, gmail_api.SUBJECT_WORDS) if in_subject else (text, gmail_api.SERVICE_WORDS)
            if ((any_words or any(self._has(where, word) for word in wanted)) and (raw in self.promotions) == promotions_tab
                    and sent >= after and (not before or sent < int(before.group(1)))
                    and (not senders or domain in senders.group(1).split(" OR "))
                    and (not excluded or domain not in excluded.group(1).split(" OR "))):
                found.append((sent, f"m{i}"))
        found = [{"id": message_id} for _, message_id in sorted(found, reverse=True)]   # newest first
        start = int(query.get("pageToken", ["0"])[0])
        size = int(query["maxResults"][0])
        reply = {"messages": found[start:start + size]}
        if start + size < len(found):
            reply["nextPageToken"] = str(start + size)
        return reply

    @staticmethod
    @functools.cache
    def _facts(raw):
        message = message_from_bytes(raw, policy=policy.default)
        body = message.get_body(("plain", "html"))
        subject = str(message["Subject"] or "").lower()
        return (parsedate_to_datetime(str(message["Date"])).timestamp(), subject,
                f"{subject} {body.get_content() if body else ''}".lower(),
                registered_domain(parseaddr(str(message["From"]))[1]))

    @staticmethod
    def _has(text, word):
        """Whole English words; Chinese words anywhere (Chinese has no spaces between words)."""
        if word.isascii():
            return re.search(rf"\b{re.escape(word)}\b", text) is not None
        return word in text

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
    app.state.scan_jobs = ScanJobs(runner=lambda work: work())    # run the scan straight away, not in a thread
    app.state.today = lambda: date(2026, 12, 6)


def start(client, days="30", detail="standard"):
    token = csrf_from(client.get("/scan").text)
    return client.post("/scan/google/start", data={"csrf_token": token, "days": days, "detail": detail},
                       follow_redirects=False)


def sign_in(client, detail="standard"):
    """Press "Sign in with Google" and return the state Google would send back."""
    response = start(client, detail=detail)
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
    page = alice.get("/scan").text
    assert 'action="/scan/google/start"' not in page and "not set up yet" in page
    app.state.settings.google_client_file = write_client(tmp_path / "c.json")
    page = alice.get("/scan").text
    assert 'action="/scan/google/start"' in page and "not set up yet" not in page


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
    assert "<strong>5</strong> found by Gmail search" in page.text and "recognized by the rules" in page.text
    assert "Gmail search details" in page.text and '<span class="tag">Netflix 1</span>' in page.text
    for name in ("Netflix", "Spotify", "Duolingo", "Hulu"):
        assert name in page.text
    assert TOKEN not in page.text and CLIENT_SECRET not in page.text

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
    assert "-in:sent" in q and "subject:(subscription OR " in q
    assert "-category:promotions" in q and "from:" not in q and "before:" not in q
    assert "category:promotions" in gmail_api.search_query(date(2026, 11, 6), promotions=True).split()
    q = gmail_api.search_query(date(2026, 11, 6), until=date(2026, 11, 7), senders=("hulu.com", "hulumail.com"))
    # a known sender AND a billing word anywhere in the email (not only the subject)
    assert "before:1794009600" in q and "from:(hulu.com OR hulumail.com) (subscription OR " in q
    assert "subject:" not in q


def test_time_windows():
    today = date(2026, 12, 6)
    windows = gmail_api.time_windows(today - timedelta(days=365), today)
    assert len(windows) == 13 and windows[0] == (date(2026, 11, 7), None)        # newest first, open-ended
    assert windows[-1][0] == today - timedelta(days=365)
    assert all(newer[0] == older[1] for newer, older in zip(windows, windows[1:]))   # no gaps
    assert gmail_api.time_windows(today - timedelta(days=7), today) == [(today - timedelta(days=7), None)]


def test_every_known_service_gets_its_own_search(google):
    gmail_api.fetch_recent(TOKEN, date(2026, 11, 6), date(2026, 12, 6))
    searches = [parse_qs(urlsplit(u).query) for u in google.urls("/messages?")]
    by_sender = {}
    for search in searches:
        q = search["q"][0]
        if " from:(" in q:
            kind = ("promotions" if " category:promotions" in q else
                    "words" if "(subscription OR " in q else "newest")
            by_sender[(q.split(" from:(")[1].split(")")[0], kind)] = int(search["maxResults"][0])
    assert by_sender[("hulu.com OR hulumail.com", "words")] == gmail_api.PER_SERVICE
    assert by_sender[("hulu.com OR hulumail.com", "promotions")] == gmail_api.PER_SERVICE_PROMOTIONS
    assert by_sender[("hulu.com OR hulumail.com", "newest")] == gmail_api.PER_SERVICE_LATEST
    assert ("netflix.com", "words") in by_sender and ("amazon.com", "promotions") in by_sender
    assert len(by_sender) == 3 * len(gmail_api.service_domains())


def test_orders_do_not_crowd_out_a_membership_email(google):
    """Amazon sends many orders; they say "payment" and "cancel" but never "membership"."""
    today = date(2026, 12, 6)
    orders = [make_email("Amazon.com <auto-confirm@amazon.com>", f"Your Amazon.com order #{100 + i}",
                         (today - timedelta(days=i)).isoformat(),
                         text="Thanks for your order. Payment method: Visa. Price: $20.00. Cancel items.")
              for i in range(10)]
    prime = make_email("Amazon Prime <prime@amazon.com>", "Welcome to Prime for Young Adult!", "2026-10-22",
                       text="Plan type: 6-month Free Trial. Renewal date: April 22, 2027. After your trial, "
                            "your membership renews at $7.49 plus tax per month.")
    google.inbox = orders + [prime]
    subjects = [m.subject for m in gmail_api.fetch_recent(TOKEN, today - timedelta(days=365), today)]
    assert "Welcome to Prime for Young Adult!" in subjects


def test_traditional_chinese_netflix_email_is_found(google):
    today = date(2026, 12, 6)
    renewal = make_email("Netflix <info@account.netflix.com>", "您的高級方案即將延續", "2026-09-28",
                         text="來信提醒您，高級方案將自動延續，您無需採取任何動作。您的方案：高級，每月 USD26.99")
    google.inbox = [renewal]
    messages = gmail_api.fetch_recent(TOKEN, today - timedelta(days=365), today)
    assert [m.subject for m in messages] == ["您的高級方案即將延續"]


def test_newest_emails_of_a_service_are_read_whatever_their_words(google):
    """An email in a language the search words don't cover still gets read (the rules or AI decide)."""
    today = date(2026, 12, 6)
    spanish = make_email("Netflix <info@account.netflix.com>", "Tu plan Premium se renovará pronto", "2026-09-28",
                         text="Tu suscripción se renovará automáticamente. Premium: USD 26,99 al mes.")
    google.inbox = [spanish]
    stats = gmail_api.SearchStats()
    messages = gmail_api.fetch_recent(TOKEN, today - timedelta(days=365), today, stats)
    assert [m.subject for m in messages] == ["Tu plan Premium se renovará pronto"]
    assert stats.by_service == {"Netflix": 1}                          # shown on the results page


def test_known_service_in_the_promotions_tab_is_found(google):
    """Gmail files some membership and trial emails under Promotions."""
    today = date(2026, 12, 6)
    trial = make_email("Amazon.com <prime@amazon.com>", "Your Prime free trial", "2026-05-02",
                       text="Your free trial of Amazon Prime ends on June 1. Membership: $14.99 a month.")
    google.inbox, google.promotions = [trial], [trial]
    subjects = [m.subject for m in gmail_api.fetch_recent(TOKEN, today - timedelta(days=365), today)]
    assert subjects == ["Your Prime free trial"]


def test_known_service_found_by_words_in_the_text(google):
    """Gmail's own search box finds "membership" in the text; the subject has no billing word."""
    today = date(2026, 12, 6)
    account = make_email("Netflix <info@account.netflix.com>", "Your Netflix account", "2026-06-15",
                         text="Your membership renews on July 15. Plan: Standard, $15.49 a month.")
    newsletter = make_email("News <hello@news.example>", "This week in tech", "2026-06-15",
                            text="Manage your subscription or unsubscribe.")
    google.inbox = [account, newsletter]
    subjects = [m.subject for m in gmail_api.fetch_recent(TOKEN, today - timedelta(days=365), today)]
    assert subjects == ["Your Netflix account"]          # the newsletter's footer is not enough


def test_promotions_tab_is_searched_last(google):
    messages = gmail_api.fetch_recent(TOKEN, date(2026, 11, 6))
    searches = [parse_qs(urlsplit(u).query)["q"][0] for u in google.urls("/messages?")]
    general = [q for q in searches if " from:(" not in q]                # not a known service's own search
    assert "-category:promotions" in searches[0] and " category:promotions" in general[-1]
    assert all("-category:promotions" in q for q in general[:-1])
    assert messages[-1].subject == "Get 3 months of Premium for $0.99"


def test_a_busy_sender_cannot_crowd_out_an_old_receipt(google):
    """400 recent food-order receipts and one Netflix receipt from ten months ago."""
    today = date(2026, 12, 6)
    google.inbox = [make_email("Uber Eats <noreply@uber.com>", f"Your receipt from Restaurant {i}",
                               (today - timedelta(days=i % 60)).isoformat(), text="Total $20.00")
                    for i in range(400)]
    google.inbox.append(make_email("Netflix <info@account.netflix.com>", "Your Netflix payment receipt",
                                   (today - timedelta(days=300)).isoformat(), text="Total charged $15.49"))
    stats = gmail_api.SearchStats()
    messages = gmail_api.fetch_recent(TOKEN, today - timedelta(days=365), today, stats)
    assert "Your Netflix payment receipt" in [m.subject for m in messages]
    assert stats.more_available                            # the page will say some emails were not read
    assert stats.headers_read <= gmail_api.MAX_LISTED and stats.downloaded <= gmail_api.MAX_FULL_EMAILS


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
    today = date(2026, 12, 6)
    windows = gmail_api.time_windows(today - timedelta(days=365), today)
    per_window = gmail_api.GENERAL_BUDGET // len(windows)
    pages = (3 * len(gmail_api.service_domains()) + len(windows) * -(-per_window // 100)
             + -(-gmail_api.PROMOTIONS_LIMIT // 100))
    worst = (pages * gmail_api.COST_LIST + gmail_api.MAX_LISTED * gmail_api.COST_HEADERS
             + gmail_api.MAX_FULL_EMAILS * gmail_api.COST_FULL)
    minutes = worst / gmail_api.UNITS_PER_MINUTE
    assert gmail_api.UNITS_PER_MINUTE < 6000               # Google's limit per user per minute
    assert minutes < 2.5                                   # even the worst case takes under 2.5 minutes


def test_pick_emails_keeps_one_of_each_kind():
    heads = [("a", "Netflix <info@account.netflix.com>", "Your receipt #1234"),
             ("b", "Netflix <info@mailer.netflix.com>", "Your receipt #1199"),   # same kind, older
             ("c", "Netflix <info@account.netflix.com>", "Your plan is changing"),
             ("d", "service@paypal.com", "Receipt for your payment to Acme"),
             ("e", "service@paypal.com", "Receipt for your payment to Globex")]
    # Netflix's first email, each PayPal receipt (PayPal pays many companies), then Netflix's second
    assert gmail_api.pick_emails(heads) == ["a", "d", "e", "c"]
    assert gmail_api.pick_emails(heads, limit=2) == ["a", "d"]


def test_pick_emails_lets_senders_take_turns():
    # Every food order has a different subject; they must not crowd out everything else
    heads = [(f"u{i}", "Uber Receipts <noreply@uber.com>", f"Your receipt from restaurant {chr(65 + i)}")
             for i in range(6)]
    heads += [("n", "Netflix <info@account.netflix.com>", "Your Netflix payment receipt")]
    heads += [(f"p{i}", "service@paypal.com", f"Receipt for your payment to Shop {chr(65 + i)}") for i in range(5)]
    assert gmail_api.pick_emails(heads, limit=8) == ["u0", "n", "p0", "p1", "p2", "p3", "p4", "u1"]
    assert len(gmail_api.pick_emails(heads)) == 12          # room for all: nothing is dropped


def test_many_matches_check_sender_and_subject_first(google, monkeypatch):
    monkeypatch.setattr(gmail_api, "MAX_FULL_EMAILS", 3)
    messages = gmail_api.fetch_recent(TOKEN, date(2026, 11, 6))
    assert len(google.urls("format=metadata")) == 5        # 5 matches > 3, so headers first
    assert len(google.urls("format=raw")) == 3 == len(messages)



# ---------- Background scans ----------
class LaterRunner:
    """Holds the scan back until the test says go, like a scan still running in its thread."""
    def __init__(self):
        self.waiting = []

    def __call__(self, work):
        self.waiting.append(work)

    def go(self):
        while self.waiting:
            self.waiting.pop(0)()


def test_progress_page_while_scanning_then_results(alice, app, google, google_ready):
    later = LaterRunner()
    app.state.scan_jobs = ScanJobs(runner=later)
    state = sign_in(alice)
    page = alice.get(f"/scan/google/callback?code=good-code&state={state}")
    assert page.url.path == "/scan/progress" and "Scanning your Gmail" in page.text
    assert '<meta http-equiv="refresh" content="2">' in page.text            # updates by itself
    # pressing the button again while it runs goes back to the progress page
    assert start(alice).headers["location"] == "/scan/progress"
    later.go()
    page = alice.get("/scan/progress")
    assert "What we found" in page.text and "Netflix" in page.text
    # the results are shown once, then the job is gone
    assert alice.get("/scan/progress", follow_redirects=False).headers["location"] == "/scan"


def test_progress_without_a_scan(alice):
    page = alice.get("/scan/progress")
    assert page.url.path == "/scan" and "No scan is running" in page.text


def test_thorough_scan_reads_more(alice, google, google_ready):
    state = sign_in(alice, detail="thorough")
    assert alice.get(f"/scan/google/callback?code=good-code&state={state}").status_code == 200
    sizes = {int(parse_qs(urlsplit(u).query)["maxResults"][0]) for u in google.urls("/messages?")
             if " from:(netflix.com)" in parse_qs(urlsplit(u).query)["q"][0]}
    assert sizes == {gmail_api.THOROUGH.per_service, gmail_api.THOROUGH.per_service_promotions,
                     gmail_api.THOROUGH.per_service_latest}


def test_scan_always_reads_a_year_thoroughly(alice, google, google_ready):
    page = alice.get("/scan").text
    assert 'name="days"' not in page and 'name="detail"' not in page       # nothing to choose
    assert "Reads the last year of your email" in page
    state = sign_in(alice)
    assert "since Dec 6, 2025" in alice.get(f"/scan/google/callback?code=good-code&state={state}").text


def test_unexpected_failure_is_reported(alice, google, google_ready, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr("app.services.scan_jobs.review", broken)
    state = sign_in(alice)
    page = alice.get(f"/scan/google/callback?code=good-code&state={state}")
    assert page.status_code == 500 and "The scan stopped unexpectedly" in page.text
    assert google.calls[-1][1] == gmail_api.REVOKE_URL                    # the token was still withdrawn


def test_finished_jobs_are_forgotten(monkeypatch):
    from app.services import scan_jobs
    jobs = ScanJobs(runner=lambda work: work())
    job = jobs.start(1, scan_jobs.ScanJob(days=30, detail="standard"), lambda job: None)
    assert jobs.get(1) is job and job.finished
    monkeypatch.setattr(scan_jobs, "KEEP_MINUTES", -1)
    assert jobs.get(1) is None


def test_thorough_scan_stays_under_the_per_minute_limit():
    t = gmail_api.THOROUGH
    worst_units = 700 + t.max_listed * gmail_api.COST_HEADERS + t.max_full * gmail_api.COST_FULL
    assert worst_units / gmail_api.UNITS_PER_MINUTE < 7.5                  # "about 7 minutes"



# ---------- The AI check starts while emails are still downloading ----------
def test_each_email_is_handed_on_as_soon_as_it_is_downloaded(google):
    arrived = []
    messages = gmail_api.fetch_recent(TOKEN, date(2026, 11, 6), date(2026, 12, 6), on_message=arrived.append)
    assert len(arrived) == len(messages) == 5
    assert {m.subject for m in arrived} == {m.subject for m in messages}


def test_scan_asks_the_ai_while_downloading_and_only_once(alice, app, google, google_ready, monkeypatch):
    from app.services import ai_check
    asked = []

    def ollama(url, payload, timeout):
        asked.append(payload["messages"][1]["content"].splitlines()[1])      # "Subject: ..."
        answer = {"reason": "ok", "kind": "receipt", "is_subscription": True}
        return {"message": {"role": "assistant", "content": json.dumps(answer)}}

    monkeypatch.setattr(ai_check, "HTTP", ollama)
    app.state.ai_checker = ai_check.AiChecker("http://ollama.test", "qwen3:4b")
    early_calls = []
    real_early = ai_check.AiChecker.early

    def spy_early(self, skip=frozenset()):
        answers = real_early(self, skip)
        real_add = answers.add
        answers.add = lambda msg: (early_calls.append(msg.subject), real_add(msg))
        return answers

    monkeypatch.setattr(ai_check.AiChecker, "early", spy_early)
    state = sign_in(alice)
    page = alice.get(f"/scan/google/callback?code=good-code&state={state}")
    assert page.status_code == 200 and "Netflix" in page.text
    assert len(early_calls) == 5                          # every downloaded email went to the AI check at once
    assert len(asked) == len(set(asked))                  # and no email was asked about twice


# ---------- Sign in with Google from the iPhone app ----------
def app_start(client):
    response = client.post("/api/scan/google/start")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["callback_scheme"] == "subscriptiondetective"
    return parse_qs(urlsplit(data["auth_url"]).query)


def test_app_google_status(alice, app, tmp_path):
    assert alice.get("/api/scan/google").json() == {"ready": False, "redirect_uri": CALLBACK}
    app.state.settings.google_client_file = write_client(tmp_path / "google_client.json")
    assert alice.get("/api/scan/google").json()["ready"] is True


def test_app_scan_runs_in_the_background(alice, make_client, google, google_ready, db_session):
    assert alice.get("/api/scan/status").json()["state"] == "none"
    query = app_start(alice)
    assert query["redirect_uri"] == [CALLBACK] and query["scope"] == [gmail_api.SCOPE]
    state = query["state"][0]

    # Google sends the sign-in sheet back; it has none of the app's cookies
    back = make_client().get(f"/scan/google/callback?code=good-code&state={state}", follow_redirects=False)
    assert back.status_code == 303
    assert back.headers["location"] == f"subscriptiondetective://gmail?state={state}"

    status = alice.get("/api/scan/status").json()               # the test runner finished it at once
    assert status["state"] == "done" and status["error"] == ""
    names = {s["name"] for s in status["result"]["suggestions"]}
    assert {"Netflix", "Spotify", "Duolingo", "Hulu"} <= names
    netflix = next(s for s in status["result"]["suggestions"] if s["name"] == "Netflix")
    assert netflix["emails"][0]["link"].startswith("https://mail.google.com/")
    assert google.calls[-1][:3] == ("POST", gmail_api.REVOKE_URL, {"token": TOKEN})
    assert db_session.query(Subscription).count() == 0
    assert alice.get("/api/scan/status").json()["state"] == "done"   # asking again is safe
    # the state works only once
    again = make_client().get(f"/scan/google/callback?code=good-code&state={state}", follow_redirects=False)
    assert again.headers["location"].startswith("/login")


def test_app_status_while_running(alice, app, make_client, google, google_ready):
    queued = []
    app.state.scan_jobs.runner = queued.append                    # don't run it yet
    state = app_start(alice)["state"][0]
    make_client().get(f"/scan/google/callback?code=good-code&state={state}", follow_redirects=False)
    status = alice.get("/api/scan/status").json()
    assert status["state"] == "running" and status["stage"] and status["result"] is None
    assert alice.post("/api/scan/google/start").status_code == 409    # one scan at a time
    queued.pop()()
    assert alice.get("/api/scan/status").json()["state"] == "done"


def test_app_scan_belongs_to_the_user_who_started_it(alice, make_client, google, google_ready):
    state = app_start(alice)["state"][0]
    bob = make_client()
    bob.post("/api/auth/register", json={"username": "bob", "password": "secret-pass-123"})
    bob.get(f"/scan/google/callback?code=good-code&state={state}", follow_redirects=False)   # bob's browser
    assert bob.get("/api/scan/status").json()["state"] == "none"
    assert alice.get("/api/scan/status").json()["state"] == "done"


def test_app_sign_in_cancelled_on_google(alice, make_client, google, google_ready):
    state = app_start(alice)["state"][0]
    back = make_client().get(f"/scan/google/callback?error=access_denied&state={state}", follow_redirects=False)
    assert back.headers["location"].startswith("subscriptiondetective://gmail?")
    status = alice.get("/api/scan/status").json()
    assert status["state"] == "failed" and "cancelled" in status["error"]
    assert google.calls == []


def test_app_scan_is_throttled(alice, app, make_client, google, google_ready):
    app.state.scan_throttle = ScanThrottle(limit=0)
    state = app_start(alice)["state"][0]
    make_client().get(f"/scan/google/callback?code=good-code&state={state}", follow_redirects=False)
    status = alice.get("/api/scan/status").json()
    assert status["state"] == "failed" and "Too many" in status["error"] and google.calls == []


def test_app_sign_in_not_set_up_or_signed_out(alice, make_client):
    response = alice.post("/api/scan/google/start")
    assert response.status_code == 400 and "google_client.json" in response.json()["detail"]
    signed_out = make_client()
    assert signed_out.post("/api/scan/google/start").status_code == 401
    assert signed_out.get("/api/scan/status").status_code == 401


def test_unknown_state_in_callback_still_needs_web_sign_in(make_client, google_ready):
    response = make_client().get("/scan/google/callback?code=good-code&state=whatever", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].startswith("/login")


def test_web_results_link_to_each_email(alice, google, google_ready):
    state = sign_in(alice)
    page = alice.get(f"/scan/google/callback?code=good-code&state={state}").text
    assert re.search(r'<a href="https://mail.google.com/mail/u/[^"]*#search/rfc822msgid%3A[^"]+" target="_blank" '
                     r'rel="noopener noreferrer">Your Netflix payment receipt</a>', page)
