"""
Shared test fixtures. pytest finds this file automatically.

Every test that asks for `app` or `client` gets a brand-new app with its own
empty database in a temporary folder, so tests never touch your real data
and cannot affect each other.
"""

import re
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

# The pretend "today" for tests (matches the sample data's reference date)
TODAY = date(2026, 12, 1)
PASSWORD = "secret-pass-123"


@pytest.fixture
def app(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'test.db'}", secret_key="test-secret")
    app = create_app(settings)
    app.state.today = lambda: TODAY      # every test runs on the same pretend day
    return app


@pytest.fixture
def client(app):
    # "with" runs the app's startup (creating tables) and shutdown
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def db_session(client, app):
    """A database session for tests that work with models directly."""
    session = app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


# ============================================================
# Helpers for signing in
# ============================================================
def api_register(client, username="alice", password=PASSWORD):
    """Create an account through the JSON API (this also signs the client in)."""
    response = client.post("/api/auth/register", json={"username": username, "password": password})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def alice(client):
    """A client signed in as "alice"."""
    api_register(client, "alice")
    return client


@pytest.fixture
def make_client(app, client):
    """Make extra clients (each with its own cookies) for multi-user tests."""
    extra = []

    def _make():
        new_client = TestClient(app)
        extra.append(new_client)
        return new_client

    yield _make
    for c in extra:
        c.close()


def csrf_from(html: str) -> str:
    """Pull the CSRF token out of a rendered form."""
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "no CSRF token in page"
    return match.group(1)


def post_form(client, url: str, data: dict, page: str | None = None):
    """Submit an HTML form like a browser: load the page first to get its CSRF token."""
    token = csrf_from(client.get(page or url).text)
    return client.post(url, data={**data, "csrf_token": token}, follow_redirects=False)


def scan_emails(client, monkeypatch, *raws, days="30"):
    """Scan these raw emails as if they came from Gmail (Sign in with Google) and return the results page."""
    from urllib.parse import parse_qs, urlsplit

    from app.core.email_scan import parse_message
    from app.services import gmail_api
    from app.services.scan_jobs import ScanJobs

    callback = "http://testserver/scan/google/callback"
    monkeypatch.setattr(gmail_api, "load_client", lambda path: gmail_api.GoogleClient("id", "secret", (callback,)))
    monkeypatch.setattr(gmail_api, "scan_gmail", lambda *args, **kwargs: ([parse_message(raw) for raw in raws], None))
    client.app.state.scan_jobs = ScanJobs(runner=lambda work: work())   # run the scan straight away
    token = csrf_from(client.get("/scan").text)
    start = client.post("/scan/google/start", data={"csrf_token": token, "days": days}, follow_redirects=False)
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    return client.get(f"/scan/google/callback?code=test-code&state={state}")
