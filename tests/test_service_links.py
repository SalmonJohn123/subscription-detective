"""The "Cancel" links next to renewal reminders."""

from datetime import date
from urllib.parse import urlparse

import pytest

from app.core.categories import KNOWN_SERVICES
from app.core.service_links import SERVICE_PAGES, cancel_link, find_service
from app.models import User
from app.services.subscriptions import create_subscription


@pytest.mark.parametrize("name, service", [
    ("Spotify", "spotify"),
    ("  SPOTIFY  ", "spotify"),
    ("Spotify Family Plan", "spotify"),
    ("Amazon Prime Video", "amazon prime video"),     # longest match wins over "amazon prime"
    ("Disney+", "disney+"),
    ("Spotifyish", None),                             # must match whole words
    ("StreamBox", None),                              # a made-up sample service
    ("", None),
])
def test_find_service(name, service):
    assert find_service(name) == service


def test_known_service_links_to_its_official_site():
    link = cancel_link("Spotify")
    assert link.official
    assert link.url == "https://www.spotify.com/account/"


def test_unknown_service_links_to_a_search():
    link = cancel_link("Stream Box & Co")
    assert not link.official
    assert link.url == "https://duckduckgo.com/?q=how+to+cancel+Stream+Box+%26+Co+subscription"


def test_every_page_is_https_and_a_known_service():
    for service, url in SERVICE_PAGES.items():
        assert urlparse(url).scheme == "https", service
        assert service in KNOWN_SERVICES, service


def test_dashboard_reminders_have_cancel_links(alice, db_session):
    user = db_session.query(User).filter_by(username="alice").one()
    for name, day in (("Spotify", date(2026, 12, 2)), ("StreamBox", date(2026, 12, 3))):
        create_subscription(db_session, user, {"name": name, "cost": 10, "billing_cycle": "monthly",
                                               "category": "", "next_payment": day})
    page = alice.get("/").text
    assert 'href="https://www.spotify.com/account/" target="_blank" rel="noopener noreferrer"' in page
    assert "Opens the official Spotify website" in page
    assert "https://duckduckgo.com/?q=how+to+cancel+StreamBox+subscription" in page
    assert page.count('class="cancel-link"') == 2


def test_subscription_list_rows_have_cancel_links(alice):
    alice.post("/api/subscriptions", json={"name": "Netflix", "cost": "15.49", "billing_cycle": "monthly",
                                           "next_payment": "2026-12-20"})
    alice.post("/api/subscriptions", json={"name": "Zzyzx Club", "cost": "5", "billing_cycle": "monthly",
                                           "next_payment": "2026-12-20"})
    page = alice.get("/subscriptions").text
    assert page.count('class="cancel-link"') == 2
    assert 'href="https://www.netflix.com/cancelplan"' in page
    assert "how+to+cancel+Zzyzx+Club+subscription" in page
    assert "This does not cancel it with the provider" in page      # Delete only removes it here
