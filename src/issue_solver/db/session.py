"""Engine and session factory plus the ``get_db`` FastAPI dependency."""

from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from issue_solver.core.config import get_settings

# Unbound factory; ``get_db`` binds it to the configured engine per session.
SessionLocal = sessionmaker(autoflush=False, expire_on_commit=False)


def create_db_engine(database_url: str) -> Engine:
    """Create an engine. SQLite gets foreign-key enforcement and its folder created."""
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        return create_engine(url, pool_pre_ping=True)

    if url.database and url.database != ":memory:":
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    # FastAPI runs sync endpoints and background tasks on different threads.
    engine = create_engine(url, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


@lru_cache
def get_engine() -> Engine:
    """Return the process-wide engine built from ``Settings.database_url``."""
    return create_db_engine(get_settings().database_url)


def get_db() -> Iterator[Session]:
    """Yield a session and always close it (use with ``Depends(get_db)``)."""
    session = SessionLocal(bind=get_engine())
    try:
        yield session
    finally:
        session.close()
