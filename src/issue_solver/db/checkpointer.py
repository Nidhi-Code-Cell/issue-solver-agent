"""Factory for the LangGraph checkpointer (SQLite for dev, PostgreSQL for prod)."""

import sqlite3
from pathlib import Path

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.sqlite import SqliteSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from sqlalchemy.engine import make_url

from issue_solver.core.config import Settings


def _postgres_conninfo(database_url: str) -> str:
    """Turn ``postgresql+psycopg://...`` into the plain libpq URL psycopg expects."""
    url = make_url(database_url).set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


def _create_sqlite_saver(path: Path) -> SqliteSaver:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Graph runs execute on worker threads, so the connection must be shareable.
    return SqliteSaver(sqlite3.connect(path, check_same_thread=False))


def _create_postgres_saver(database_url: str) -> PostgresSaver:
    # LangGraph requires autocommit connections that return dict rows.
    pool = ConnectionPool(
        conninfo=_postgres_conninfo(database_url),
        kwargs={"autocommit": True, "row_factory": dict_row},
        open=False,
    )
    pool.open()  # starts connecting in the background; does not block or need a live server
    return PostgresSaver(pool)  # type: ignore[arg-type]


def create_checkpointer(settings: Settings | None = None) -> BaseCheckpointSaver[str]:
    """Return ``SqliteSaver`` for SQLite URLs or ``PostgresSaver`` for PostgreSQL URLs.

    For PostgreSQL, call ``.setup()`` once at application startup to create its tables.
    """
    settings = settings or Settings()
    backend = make_url(settings.database_url).get_backend_name()
    if backend == "sqlite":
        return _create_sqlite_saver(settings.checkpoint_db_path)
    if backend == "postgresql":
        return _create_postgres_saver(settings.database_url)
    raise ValueError(f"Unsupported database backend for checkpointing: {backend!r}")
