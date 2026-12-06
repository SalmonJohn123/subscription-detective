"""
Database connection.

SQLAlchemy talks to the database for us. An "engine" knows how to connect,
and a "session" is one unit of work (a few reads/writes that are saved
together with commit()).
"""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.models import Base


def make_engine(database_url: str) -> Engine:
    engine = create_engine(
        database_url,
        # SQLite only allows the thread that opened a connection to use it by default;
        # the web server handles requests on several threads, so turn that check off.
        connect_args={"check_same_thread": False} if database_url.startswith("sqlite") else {},
    )

    if database_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _enable_foreign_keys(dbapi_connection, _record):
            # SQLite ignores foreign keys unless this is switched on for each connection
            dbapi_connection.execute("PRAGMA foreign_keys = ON")

    return engine


def init_db(engine: Engine) -> None:
    """Create any tables that do not exist yet."""
    Base.metadata.create_all(engine)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def get_db(request: Request) -> Iterator[Session]:
    """FastAPI dependency: open a session for one request and always close it afterwards."""
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()
