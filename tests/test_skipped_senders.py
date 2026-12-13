"""Senders that email scans skip: the built-in list (banks, ticket sellers, ...) and each user's own."""

from datetime import date, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import api_register, csrf_from, scan_emails
from emails import make_email

from app.core.email_scan import NOT_SUBSCRIPTION_DOMAINS
from app.models import User
from app.services import gmail_api, skipped_senders
from test_gmail_scan import TOKEN, google  # noqa: F401  (the fake Google fixture)

# Made-up emails the rules take for a subscription
LENSCRAFTERS = make_email("LensCrafters <hello@email.lenscrafters.com>", "Your membership receipt", "2026-11-20",
                          text="Thanks for your payment. Vision plan membership: $12.00 per month.")
EYEDOC = make_email("Bright Eyes Optical <billing@brighteyes.example>", "Your membership receipt", "2026-11-22",
                    text="Thanks for your payment. Eye care plan membership: $9.00 per month.")
SPOTIFY = make_email("Spotify <no-reply@spotify.com>", "Your Spotify Premium receipt", "2026-11-20",
                     text="Premium Individual $11.99 / month\nTotal $11.99\n")


@pytest.fixture
def scan_day(app):
    app.state.today = lambda: date(2026, 12, 6)


def scan(client, monkeypatch, *raws):
    return " ".join(scan_emails(client, monkeypatch, *raws).text.split())


def user_named(db_session, name="alice"):
    return db_session.query(User).filter_by(username=name).one()


# ---------- The list ----------
@pytest.mark.parametrize("value, domain", [
    ("lenscrafters.com", "lenscrafters.com"),
    ("  LensCrafters.COM ", "lenscrafters.com"),
    ("hello@email.lenscrafters.com", "lenscrafters.com"),
    ("LensCrafters <hello@email.lenscrafters.com>", "lenscrafters.com"),
    ("shop.co.uk", "shop.co.uk"),
    ("not a domain", None), ("", None), ("javascript:alert(1)", None), ("x" * 120 + ".com", None),
])
def test_clean_domain(value, domain):
    assert skipped_senders.clean_domain(value) == domain


def test_add_list_remove(alice, db_session):
    user = user_named(db_session)
    added = skipped_senders.add(db_session, user, ["brighteyes.example", "BrightEyes.EXAMPLE", "nonsense", "chase.com"])
    assert added == ["brighteyes.example"]            # repeats, junk and built-in ones are ignored
    assert skipped_senders.list_yours(db_session, user) == ["brighteyes.example"]
    assert {"brighteyes.example", "chase.com", "ticketmaster.com"} <= skipped_senders.skip_set(db_session, user)
    assert skipped_senders.remove(db_session, user, "brighteyes.example")
    assert not skipped_senders.remove(db_session, user, "brighteyes.example")
    assert skipped_senders.list_yours(db_session, user) == []


def test_limit_per_user(alice, db_session, monkeypatch):
    monkeypatch.setattr(skipped_senders, "MAX_PER_USER", 2)
    user = user_named(db_session)
    skipped_senders.add(db_session, user, ["a.com", "b.com"])
    with pytest.raises(ValueError, match="at most 2"):
        skipped_senders.add(db_session, user, ["c.com"])


def test_built_in_list_has_no_subscription_services():
    from app.core.email_scan import SENDER_DOMAINS
    assert not NOT_SUBSCRIPTION_DOMAINS & set(SENDER_DOMAINS)
    assert {"bankofamerica.com", "ticketmaster.com", "lenscrafters.com"} <= NOT_SUBSCRIPTION_DOMAINS


# ---------- In a scan ----------
def test_skipped_sender_never_becomes_a_suggestion(alice, scan_day, monkeypatch):
    page = scan(alice, monkeypatch, EYEDOC, SPOTIFY)
    assert 'value="Bright Eyes Optical"' in page                       # the rules fell for it
    token = csrf_from(alice.get("/scan").text)
    response = alice.post("/scan/skip-senders", data={"csrf_token": token, "domain": ["brighteyes.example"]})
    assert "Future scans will skip brighteyes.example" in response.text

    page = scan(alice, monkeypatch, EYEDOC, SPOTIFY)
    assert 'value="Bright Eyes Optical"' not in page and 'value="Spotify"' in page
    assert "Skipped sender" in page and "1 recognized by the rules" in page.replace("<strong>", "").replace("</strong>", "")


def test_built_in_senders_are_skipped(alice, scan_day, monkeypatch):
    page = scan(alice, monkeypatch, LENSCRAFTERS, SPOTIFY)
    assert 'value="LensCrafters"' not in page and "Skipped sender" in page


def test_results_page_offers_to_skip_unhelpful_senders(alice, scan_day, monkeypatch):
    page = scan(alice, monkeypatch, EYEDOC, SPOTIFY, make_email("Shop <orders@shop.example>", "Your order has shipped",
                                                     "2026-11-29", text="On its way."))
    assert 'action="/scan/skip-senders"' in page
    assert 'name="domain" value="shop.example"' in page                # not recognized: can be skipped
    assert 'name="domain" value="spotify.com"' not in page             # suggested: no tick box


def test_skip_needs_the_form_token(alice):
    assert alice.post("/scan/skip-senders", data={"domain": "x.com"}).status_code == 400


def test_skip_with_nothing_new(alice):
    token = csrf_from(alice.get("/scan").text)
    response = alice.post("/scan/skip-senders", data={"csrf_token": token, "domain": "chase.com"})
    assert "No new senders to skip." in response.text


# ---------- Gmail ----------
def test_gmail_search_leaves_skipped_senders_out(google):  # noqa: F811
    today = date(2026, 12, 6)
    gmail_api.fetch_recent(TOKEN, today - timedelta(days=60), today,
                           skip=frozenset({"lenscrafters.com", "uber.com"}))
    queries = [parse_qs(urlsplit(u).query)["q"][0] for u in google.urls("/messages?")]
    general = [q for q in queries if " from:(" not in q]
    assert general and all("-from:(lenscrafters.com OR uber.com)" in q for q in general)
    assert not any(" from:(uber.com)" in q for q in queries)         # a skipped service gets no search
    assert any(" from:(netflix.com)" in q for q in queries)


# ---------- Settings ----------
def test_settings_add_and_remove(alice):
    page = alice.get("/settings").text
    assert "You haven't skipped any senders yet." in page and "ticketmaster.com" in page
    token = csrf_from(page)
    page = alice.post("/settings/skipped-senders", data={"csrf_token": token, "domain": "hello@lenscrafters.com"}).text
    assert "lenscrafters.com is always skipped." in page               # it is on the built-in list
    page = alice.post("/settings/skipped-senders", data={"csrf_token": token, "domain": "brighteyes.example"}).text
    assert 'aria-label="Stop skipping brighteyes.example"' in page
    page = alice.post("/settings/skipped-senders/remove", data={"csrf_token": token, "domain": "brighteyes.example"}).text
    assert "Email scans will look at brighteyes.example again." in page
    page = alice.post("/settings/skipped-senders", data={"csrf_token": token, "domain": "not a domain"}).text
    assert "Enter a sender&#39;s domain" in page


# ---------- API ----------
def test_api(alice, make_client):
    data = alice.get("/api/scan/skipped-senders").json()
    assert data["yours"] == [] and "chase.com" in data["built_in"]
    data = alice.post("/api/scan/skipped-senders", json={"domains": ["brighteyes.example", "junk"]}).json()
    assert data["yours"] == ["brighteyes.example"]
    bob = make_client()
    api_register(bob, "bob")
    assert bob.get("/api/scan/skipped-senders").json()["yours"] == []      # each user has their own list
    assert bob.delete("/api/scan/skipped-senders/brighteyes.example").status_code == 404
    assert alice.delete("/api/scan/skipped-senders/brighteyes.example").json()["yours"] == []


def test_api_needs_sign_in(client):
    assert client.get("/api/scan/skipped-senders").status_code == 401
