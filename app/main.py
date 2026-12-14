"""
Creates the FastAPI application.

Run the development server with:
    python -m uvicorn app.main:app --reload
Then open http://127.0.0.1:8000 (web pages) or http://127.0.0.1:8000/docs (API).
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from datetime import date
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app import __version__
from app.api import auth, health, insights, notifications, scan, subscriptions, transfer
from app.config import Settings, load_settings
from app.db import init_db, make_engine, make_session_factory
from app.deps import LoginRequired, login_redirect_url
from app.models import User
from app.services import gmail_api
from app.services import notifications as reminder_service
from app.services.ai_check import make_checker
from app.services.category_lookup import wikidata_description
from app.services.throttle import ScanThrottle
from app.services.scan_jobs import ScanJobs
from app.services.mailer import make_mailer
from app.web import (auth_pages, insight_pages, notification_pages, pages, scan_pages, subscription_pages,
                     transfer_pages)
from app.web.templating import render

APP_DIR = Path(__file__).resolve().parent

SESSION_DAYS = 14

log = logging.getLogger("subscription_detective")


async def reminder_loop(app: FastAPI, interval_minutes: int) -> None:
    """While the server runs: make reminders and send reminder emails every so often."""
    while True:
        try:
            report = await asyncio.to_thread(
                reminder_service.run_all, app.state.session_factory, app.state.today(),
                app.state.mailer, app.state.settings.base_url)
            if report.created or report.emailed or report.errors:
                log.warning("Reminders: %d new, %d emailed, problems: %s", report.created, report.emailed,
                            "; ".join(report.errors) or "none")
        except Exception:                     # never let one bad run stop the loop
            log.exception("Reminder run failed")
        await asyncio.sleep(interval_minutes * 60)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build a new app. Tests pass their own settings (for example a temporary database)."""
    settings = settings or load_settings()
    engine = make_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db(engine)          # runs once when the server starts
        task = None
        if settings.reminder_interval_minutes > 0:
            task = asyncio.create_task(reminder_loop(app, settings.reminder_interval_minutes))
        yield
        if task:                 # runs once when the server stops
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        engine.dispose()

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description="Track recurring subscriptions, renewals and spending.\n\n"
                    "Sign in with `POST /api/auth/login` (or register first); "
                    "the session cookie then authorizes the other endpoints.",
        lifespan=lifespan,
    )
    # Shared objects that request handlers can reach through request.app.state
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.today = date.today          # tests swap this to pretend it is another day
    app.state.scan_throttle = ScanThrottle()   # limits Gmail scans per user
    app.state.scan_jobs = ScanJobs()           # Google scans running in the background (memory only)
    app.state.google_app_signins = gmail_api.AppSignIns()   # Google sign-ins started in the iPhone app
    app.state.mailer = make_mailer(settings)   # sends (or saves) reminder emails
    # Looks unknown service names up on Wikidata to suggest a category (None = switched off)
    app.state.category_lookup = wikidata_description if settings.category_lookup else None
    app.state.lookup_throttle = ScanThrottle(limit=30, window=600)
    # Small local AI model that double-checks email scan results (None = switched off)
    app.state.ai_checker = make_checker(settings.ollama_url, settings.ollama_model)

    # Signed session cookie: remembers who is logged in. The cookie is signed with
    # the secret key, so users can read it but cannot change it (e.g. to another user_id).
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="sd_session",
        max_age=SESSION_DAYS * 24 * 3600,
        same_site="lax",
    )

    @app.exception_handler(LoginRequired)
    async def redirect_to_login(request: Request, exc: LoginRequired):
        return RedirectResponse(login_redirect_url(exc.next_path), status_code=303)

    @app.exception_handler(StarletteHTTPException)
    async def friendly_errors(request: Request, exc: StarletteHTTPException):
        """JSON errors for /api/..., a readable HTML page for everything else."""
        if request.url.path.startswith(("/api", "/docs", "/openapi", "/static")):
            return await http_exception_handler(request, exc)
        with app.state.session_factory() as db:
            user_id = request.session.get("user_id")
            user = db.get(User, user_id) if user_id else None
            return render(request, "error.html", {"status": exc.status_code, "message": exc.detail},
                          user=user, status_code=exc.status_code)

    app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
    for router in (health.router, auth.router, subscriptions.router, insights.router, transfer.router,
                   scan.router, notifications.router, pages.router, auth_pages.router, subscription_pages.router,
                   insight_pages.router, transfer_pages.router, scan_pages.router, notification_pages.router):
        app.include_router(router)
    return app


app = create_app()
