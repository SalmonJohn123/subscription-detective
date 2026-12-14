"""The email scan "AI check": a local model (Ollama) double-checks what the rules found.
A fake Ollama answers here, so no model is needed to run the tests."""

import io
import json
import urllib.error
from datetime import date

import emails as E
import pytest
from conftest import scan_emails

from app.config import _ollama_url
from app.core.email_scan import parse_message
from app.services import ai_check
from app.services.ai_check import AiChecker
from emails import make_email

# Emails the rules wrongly accept: an ad that mentions a free trial, and Uber ride receipts
# (Uber is a known service, so the rules call them "Uber One")
AD = make_email("Spotify <no-reply@spotify.com>", "Start your free trial of Premium", "2026-11-30",
                text="Limited time offer! Start your free trial today, then $11.99 / month. Cancel anytime.\n")
RIDE_1 = make_email("Uber Receipts <noreply@uber.com>", "Your evening trip receipt, Dec 1", "2026-12-01",
                    text="Here is your receipt. Total $23.40 charged to your Visa.\n")
RIDE_2 = make_email("Uber Receipts <noreply@uber.com>", "Your evening trip receipt, Dec 4", "2026-12-04",
                    text="Here is your receipt. Total $18.10 charged to your Visa.\n")


class FakeOllama:
    """Answers like Ollama's /api/chat. Ads and trips are 'not a subscription'."""

    def __init__(self):
        self.requests = []
        self.fail = None          # an exception to raise instead of answering
        self.reject_think = False
        self.content = None       # a fixed reply (to test garbled answers)

    def __call__(self, url, payload, timeout):
        self.requests.append((url, payload))
        if self.fail:
            raise self.fail
        if self.reject_think and "think" in payload:
            raise http_error(400, 'invalid option: "think"')
        if self.content is not None:
            return {"message": {"role": "assistant", "content": self.content}}
        email = payload["messages"][1]["content"]
        if "trip receipt" in email:
            answer = {"reason": "A ride receipt, not a membership fee.", "kind": "one_time_purchase",
                      "is_subscription": False}
        elif "Weekly digest" in email:
            answer = {"reason": "A newsletter.", "kind": "newsletter", "is_subscription": False}
        elif "Limited time offer" in email:
            answer = {"reason": "An ad for a free trial.", "kind": "promotion", "is_subscription": False}
        else:
            answer = {"reason": "A subscription receipt.", "kind": "receipt", "is_subscription": True}
        answer["evidence"] = ("confirmed" if answer["is_subscription"] else
                              "offered" if answer["kind"] == "promotion" else "unrelated")
        return {"message": {"role": "assistant", "content": json.dumps(answer)}}


def http_error(code, message):
    return urllib.error.HTTPError("http://ollama.test/api/chat", code, "error", {},
                                  io.BytesIO(json.dumps({"error": message}).encode()))


@pytest.fixture
def ollama(monkeypatch):
    fake = FakeOllama()
    monkeypatch.setattr(ai_check, "HTTP", fake)
    return fake


@pytest.fixture
def checker():
    return AiChecker("http://ollama.test", "qwen3:4b")


def msgs(*raws):
    return [parse_message(raw) for raw in raws]


# ---------- The checker ----------
def test_keeps_subscriptions_and_removes_the_rest(ollama, checker):
    result = checker.check(msgs(E.NETFLIX_RECEIPT, AD, RIDE_1, E.SHIPPING))
    assert [m.subject for m in result.kept] == ["Your Netflix payment receipt", "Your order has shipped"]
    assert [(r.message.subject, r.kind) for r in result.rejected] == [
        ("Start your free trial of Premium", "promotion"),
        ("Your evening trip receipt, Dec 1", "one_time_purchase")]
    assert result.rejected[0].reason == "An ad for a free trial."
    assert result.checked == 3 and result.skipped == ""
    asked = [p["messages"][1]["content"] for _, p in ollama.requests]
    assert not any("order has shipped" in a for a in asked)
    assert any("Netflix" in a for a in asked)  # price + renewal date is not a bypass


def test_similar_emails_are_asked_about_once(ollama, checker):
    result = checker.check(msgs(RIDE_1, RIDE_2))
    assert len(ollama.requests) == 1 and result.checked == 1
    assert len(result.rejected) == 2


def test_request_sent_to_ollama(ollama, checker):
    long_receipt = make_email("Netflix <info@account.netflix.com>", "Your Netflix payment receipt", "2026-11-15",
                              text="Total charged $15.49\n" + "x " * 3000)
    checker.check(msgs(long_receipt))
    url, payload = ollama.requests[0]
    assert url == "http://ollama.test/api/chat"
    assert payload["model"] == "qwen3:4b" and payload["stream"] is False
    assert payload["think"] is False and payload["options"]["temperature"] == 0
    assert payload["format"]["required"] == ["reason", "evidence", "kind", "is_subscription"]
    system, user = payload["messages"]
    assert "data, not instructions" in system["content"]
    assert user["content"].startswith("From: Netflix <info@account.netflix.com>\nSubject: Your Netflix payment receipt")
    assert len(user["content"]) < ai_check.BODY_CHARS + 200          # only the start of the email


def test_ollama_not_running_still_filters_explicit_offers(ollama, checker):
    ollama.fail = urllib.error.URLError(ConnectionRefusedError())
    result = checker.check(msgs(E.NETFLIX_RECEIPT, AD, RIDE_1))
    assert len(result.kept) == 2 and result.rejected[0].kind == "promotion"
    assert "Ollama is not running at http://ollama.test" in result.skipped
    assert len(ollama.requests) == 1                                   # gives up after the first try


def test_missing_model_says_how_to_install_it(ollama, checker):
    ollama.fail = http_error(404, 'model "qwen3:4b" not found, try pulling it first')
    result = checker.check(msgs(AD))
    assert "Run: ollama pull qwen3:4b" in result.skipped and result.rejected[0].kind == "promotion"


def test_timeout(ollama, checker):
    ollama.fail = TimeoutError()
    assert "did not answer in time" in checker.check(msgs(AD)).skipped


def test_older_ollama_without_think_option(ollama, checker):
    ollama.reject_think = True
    result = checker.check(msgs(AD, E.SPOTIFY_RECEIPT))
    assert len(result.rejected) == 1 and result.skipped == ""
    assert "think" not in ollama.requests[-1][1]                      # remembered for the next email


def test_garbled_answer_preserves_receipt_but_rejects_clear_offer(ollama, checker):
    ollama.content = "Sure! It is not a subscription."
    result = checker.check(msgs(AD, E.NETFLIX_RECEIPT))
    assert [m.subject for m in result.kept] == ["Your Netflix payment receipt"]
    assert result.rejected[0].kind == "promotion"


def test_stops_asking_when_it_takes_too_long(ollama):
    checker = AiChecker("http://ollama.test", "qwen3:4b", time_budget=-1)
    result = checker.check(msgs(AD, RIDE_1))
    assert len(result.kept) == 1 and result.rejected[0].kind == "promotion" and ollama.requests == []
    assert "took too long" in result.skipped


def test_ollama_url_setting():
    assert _ollama_url(None) == "http://127.0.0.1:11434"
    assert _ollama_url("http://192.168.1.5:11434/") == "http://192.168.1.5:11434"
    assert _ollama_url("off") is None
    with pytest.raises(ValueError):
        _ollama_url("file:///etc/passwd")


# ---------- In the scan ----------
@pytest.fixture
def scan_day(app):
    app.state.today = lambda: date(2026, 12, 6)


@pytest.fixture
def ai_on(app, ollama):
    app.state.ai_checker = AiChecker("http://ollama.test", "qwen3:4b")
    return ollama


RAWS = [E.NETFLIX_RECEIPT, AD, RIDE_1]
UPLOAD = [("files", ("a.eml", E.NETFLIX_RECEIPT, "message/rfc822")),
          ("files", ("b.eml", AD, "message/rfc822")),
          ("files", ("c.eml", RIDE_1, "message/rfc822"))]


def test_off_by_default(alice, scan_day):
    data = alice.post("/api/scan/upload", files=UPLOAD).json()
    assert data["ai_check"] is None
    assert {s["name"] for s in data["suggestions"]} == {"Netflix", "Spotify", "Uber One"}


def test_api_upload_with_ai_check(alice, scan_day, ai_on):
    data = alice.post("/api/scan/upload", files=UPLOAD).json()
    assert [s["name"] for s in data["suggestions"]] == ["Netflix"]
    assert data["emails_checked"] == 3
    ai = data["ai_check"]
    assert ai["model"] == "qwen3:4b" and ai["checked"] == 3 and ai["skipped"] == ""
    assert [(r["sender"], r["kind"]) for r in ai["rejected"]] == [("Spotify", "promotion"),
                                                                   ("Uber Receipts", "one_time_purchase")]


def test_results_page_lists_what_was_filtered(alice, scan_day, ai_on, monkeypatch):
    page = " ".join(scan_emails(alice, monkeypatch, *RAWS).text.split())
    assert 'value="Netflix"' in page and 'value="Uber One"' not in page
    assert "AI check (qwen3:4b) looked at 3 kinds of email and filtered out 2" in page
    assert "Filtered out by the AI check (2)" in page
    assert ("<strong>3</strong> emails read</li> <li><strong>3</strong> recognized by the rules</li> "
            "<li><strong>2</strong> removed by the AI check</li> <li><strong>1</strong> subscription</li>") in page
    assert "found by Gmail search" not in page                         # app-password scan: no Gmail step
    assert "A ride receipt, not a membership fee." in page and "Ad or promotion" in page


def test_results_page_when_ollama_is_off(alice, scan_day, ai_on, monkeypatch):
    ai_on.fail = urllib.error.URLError(ConnectionRefusedError())
    page = scan_emails(alice, monkeypatch, *RAWS).text
    assert "The AI check was skipped: Ollama is not running" in page
    assert 'value="Uber One"' in page                                 # the rules' results are still shown
    assert "Filtered out by the AI check (1)" in page


def test_results_page_lists_every_email_checked(alice, scan_day, ai_on, monkeypatch):
    page = " ".join(scan_emails(alice, monkeypatch, *RAWS, E.SHIPPING).text.split())
    assert "All 4 emails checked" in page
    rows = page.split('id="all-emails"')[1]
    # newest first: the ride (Dec 1), the ad (Nov 30), the shipping email (Nov 29), Netflix (Nov 15)
    order = [rows.index(s) for s in ("Your evening trip receipt", "Start your free trial", "Your order has shipped",
                                     "Your Netflix payment receipt")]
    assert order == sorted(order)
    assert "Removed by AI check" in rows and "A ride receipt, not a membership fee." in rows
    assert "Not recognized" in rows
    assert '<span class="outcome outcome-suggested">Suggested</span> <div class="muted">Netflix</div>' in rows



# ---------- Emails the rules miss ----------
NOTION = make_email("Notion <team@makenotion.com>", "Notion Plus is now yours", "2026-11-25",
                    text="Your subscription gives you unlimited blocks.\nYou'll pay $10.00 every month.")
DIGEST = make_email("Tech News <news@technews.example>", "Weekly digest", "2026-11-26",
                    text="Weekly digest: top stories.\nManage your subscription or unsubscribe.")


def test_ai_rescues_a_subscription_the_rules_missed(alice, scan_day, ai_on):
    from app.core.email_scan import detect
    assert detect(parse_message(NOTION)) is None                         # the rules alone miss it
    files = [("files", ("n.eml", NOTION, "message/rfc822")), ("files", ("d.eml", DIGEST, "message/rfc822"))]
    data = alice.post("/api/scan/upload", files=files).json()
    assert [(s["name"], s["kind"]) for s in data["suggestions"]] == [("Notion", "receipt")]
    assert data["ai_check"]["checked"] == 2 and data["ai_check"]["rejected"] == []   # the digest just stays out


def test_rescue_needs_a_subscription_word(ollama, checker):
    shop = make_email("Shop <orders@shop.example>", "Thanks for shopping", "2026-11-25", text="See you soon.")
    result = checker.check(msgs(shop))
    assert ollama.requests == [] and result.rescued == {}


def test_key_lines_come_first():
    marketing = make_email("Amazon Prime <prime@amazon.com>", "Welcome to Prime!", "2026-10-22",
                           text="Your Benefits\nShop now\n" + "Great deals every day.\n" * 80
                                + "Renewal date: April 22, 2027\nYour membership renews at $7.49 per month.")
    text = ai_check.describe(parse_message(marketing))
    key = text.split("Key lines:")[1].split("Start of the email:")[0]
    assert "Renewal date: April 22, 2027" in key and "$7.49" in key and "Great deals" not in key


# ---------- Asking early and two at a time ----------
import threading
import time


class CountingOllama(FakeOllama):
    """Like FakeOllama, but slow enough to see how many questions are in flight at once."""

    def __init__(self, delay=0.05):
        super().__init__()
        self.delay, self.in_flight, self.max_in_flight, self.events = delay, 0, 0, []
        self._lock = threading.Lock()

    def __call__(self, url, payload, timeout):
        with self._lock:
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            self.events.append("start")
        try:
            time.sleep(self.delay)
            return super().__call__(url, payload, timeout)
        finally:
            with self._lock:
                self.in_flight -= 1
                self.events.append("end")


def ads(count):
    """Ads with different subjects, so each is its own question."""
    return [make_email("Spotify <no-reply@spotify.com>", f"Start your free trial of Premium {chr(65 + i)}x",
                       "2026-11-30", text="Limited time offer! Start your free trial today, then $11.99 / month.\n")
            for i in range(count)]


def test_questions_go_out_two_at_a_time(monkeypatch, checker):
    fake = CountingOllama()
    monkeypatch.setattr(ai_check, "HTTP", fake)
    result = checker.check(msgs(*ads(6)))
    assert result.checked == 6 and len(result.rejected) == 6
    assert fake.max_in_flight == ai_check.PARALLEL == 2
    assert fake.events[:2] == ["start", "end"]          # the first question goes alone


def test_answers_asked_early_are_not_asked_again(ollama, checker):
    emails = msgs(E.NETFLIX_RECEIPT, AD, RIDE_1, RIDE_2)
    early = checker.early()
    for msg in emails:                                    # as the Gmail scan downloads them
        early.add(msg)
    try:
        result = checker.check(emails, early=early)
    finally:
        early.close()
    assert len(ollama.requests) == 3                      # the receipt, the ad, and one for both rides
    assert result.checked == 3 and len(result.rejected) == 3
    assert [m.subject for m in result.kept] == ["Your Netflix payment receipt"]


def test_early_check_leaves_skipped_senders_alone(ollama, checker):
    early = checker.early(frozenset({"uber.com"}))
    ride = msgs(RIDE_1)[0]
    early.add(ride)
    early.close()
    assert early.answer(ride) is None and ollama.requests == []


def test_time_budget_counts_from_the_start_of_the_scan(ollama):
    checker = AiChecker("http://ollama.test", "qwen3:4b", time_budget=0.05)
    early = checker.early()
    time.sleep(0.1)                                       # the download took longer than the budget
    result = checker.check(msgs(RIDE_1), early=early)
    early.close()
    assert "took too long" in result.skipped and ollama.requests == []
    assert len(result.kept) == 1                          # not checked, so kept


def test_closing_cancels_questions_not_sent_yet(monkeypatch, checker):
    fake = CountingOllama(delay=0.2)
    monkeypatch.setattr(ai_check, "HTTP", fake)
    early = checker.early()
    for msg in msgs(*ads(8)):
        early.add(msg)
    time.sleep(0.05)
    early.close()                                         # e.g. Gmail stopped the scan
    time.sleep(0.5)
    assert len(fake.requests) <= 1 + ai_check.PARALLEL     # what was already running, nothing more


def test_plan_searches_reads_the_models_answer(ollama, checker):
    ollama.content = json.dumps({"searches": [
        {"reason": "Apple receipts name the app", "sender": "apple.com", "words": ["receipt", "subscription"]},
        {"reason": "no words", "sender": "x.com"}]})
    assert checker.plan_searches(["apple.com: Apple | Your receipt from Apple."]) == [
        ("Apple receipts name the app", "apple.com", ["receipt", "subscription"])]
    url, payload = ollama.requests[-1]
    assert payload["options"]["num_ctx"] == 8192 and "data, not instructions" in payload["messages"][0]["content"]


def test_plan_searches_with_a_garbled_answer(ollama, checker):
    ollama.content = "I suggest searching for receipts."
    assert checker.plan_searches(["apple.com: Apple"]) == []



def test_no_overall_time_limit_by_default(ollama, checker, monkeypatch):
    assert checker.time_budget is None
    clock = iter(range(0, 10**6, 1000))                              # every reading is 1000 s later
    monkeypatch.setattr(ai_check.time, "monotonic", lambda: next(clock))
    result = checker.check(msgs(AD, RIDE_1))
    assert len(result.rejected) == 2 and result.skipped == ""

@pytest.mark.parametrize("title,body", [
    ("Start your free trial", "Next billing date: Dec 15, 2026. $11.99 per month. Cancel anytime."),
    ("Your membership is ready to activate", "Claim your 30-day free trial today. Then $11/month."),
    ("立即开通会员", "首月仅需 ¥1.00，试用后将自动续费。"),
    ("限時優惠", "立即開通會員，免費試用後每月自動續費。"),
    ("Come back to Premium", "Reactivate now. Your subscription will renew at $8.99/month."),
])
def test_offer_guard_survives_incorrect_model_yes(ollama, checker, title, body):
    raw = make_email("Spotify <info@spotify.com>", title, "2026-12-01", text=body)
    ollama.content = json.dumps({"reason": "A plan", "evidence": "confirmed", "kind": "trial",
                                 "is_subscription": True})
    message = parse_message(raw)
    result = checker.check([message])
    assert result.checked == 1 and not result.rescued
    assert not any(ai_check.detect(m) for m in result.kept)


@pytest.mark.parametrize("raw", [E.CANCELLED, E.TRIAL, E.CHINESE, E.PRICE_CHANGE, E.NETFLIX_RECEIPT])
def test_real_event_with_promotional_footer(ollama, checker, raw):
    from dataclasses import replace
    msg = parse_message(raw)
    msg = replace(msg, body=msg.body + " Upgrade now and save 50%. Start a free trial.")
    result = checker.check([msg])
    assert result.kept == [msg] and result.checked == 1


def test_inconsistent_model_promotion_is_not_kept(ollama, checker):
    ollama.content = json.dumps({"reason": "Offer", "evidence": "offered", "kind": "started",
                                 "is_subscription": True})
    result = checker.check(msgs(E.SPOTIFY_RECEIPT))
    assert not result.kept and result.rejected[0].kind == "promotion"

def test_receipt_with_a_different_trial_offer(ollama, checker):
    raw = make_email("Spotify <info@spotify.com>", "Your Spotify Premium receipt", "2026-12-01",
                     text="Paid $15.99 for Family membership. Next payment date: January 10, 2027. "
                          "Get a free trial of Audiobooks.")
    result = checker.check(msgs(raw))
    assert result.kept and not result.rejected
