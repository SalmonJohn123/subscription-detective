"""
Database connection.

SQLAlchemy talks to the database for us. An "engine" knows how to connect,
and a "session" is one unit of work (a few reads/writes that are saved
together with commit()).
"""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import create_engine, event, inspect, text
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
    """Create any tables that do not exist yet, and add new columns to old tables."""
    Base.metadata.create_all(engine)
    add_missing_columns(engine)


def add_missing_columns(engine: Engine) -> list[str]:
    """create_all() never changes a table that already exists, so a database made by an
    older version would miss newer columns. Add them (empty, or with their default).
    Only adding is done here: nothing is ever renamed or deleted, so no data is lost."""
    added = []
    existing_tables = set(inspect(engine).get_table_names())
    with engine.begin() as connection:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            present = {column["name"] for column in inspect(connection).get_columns(table.name)}
            for column in table.columns:
                if column.name in present:
                    continue
                if not column.nullable and column.server_default is None:
                    raise RuntimeError(f"Cannot add {table.name}.{column.name}: it needs a server_default")
                column_type = column.type.compile(dialect=engine.dialect)
                default = f" DEFAULT {column.server_default.arg}" if column.server_default is not None else ""
                connection.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {column_type}{default}'))
                added.append(f"{table.name}.{column.name}")
    return added


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def get_db(request: Request) -> Iterator[Session]:
    """FastAPI dependency: open a session for one request and always close it afterwards."""
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()
