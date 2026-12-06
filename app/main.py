"""
Creates the FastAPI application.

Run the development server with:
    python -m uvicorn app.main:app --reload
Then open http://127.0.0.1:8000 (web pages) or http://127.0.0.1:8000/docs (API).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api import health
from app.config import Settings, load_settings
from app.db import init_db, make_engine, make_session_factory
from app.web import pages

APP_DIR = Path(__file__).resolve().parent


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build a new app. Tests pass their own settings (for example a temporary database)."""
    settings = settings or load_settings()
    engine = make_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db(engine)          # runs once when the server starts
        yield
        engine.dispose()         # runs once when the server stops

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description="Track recurring subscriptions, renewals and spending.",
        lifespan=lifespan,
    )
    # Shared objects that request handlers can reach through request.app.state
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)

    app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
    app.include_router(health.router)
    app.include_router(pages.router)
    return app


app = create_app()
