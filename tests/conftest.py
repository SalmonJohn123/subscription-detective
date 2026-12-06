"""
Shared test fixtures. pytest finds this file automatically.

Every test that asks for `app` or `client` gets a brand-new app with its own
empty database in a temporary folder, so tests never touch your real data
and cannot affect each other.
"""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def app(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'test.db'}", secret_key="test-secret")
    return create_app(settings)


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
