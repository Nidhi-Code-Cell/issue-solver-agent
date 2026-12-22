"""Fixtures for the graph-node tests: an isolated SQLite database and a seeded run."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from node_support import REPO_URL, RUN_ID
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from issue_solver.db.models import Base
from issue_solver.db.repository import RunRepository
from issue_solver.db.session import SessionLocal, create_db_engine


@pytest.fixture
def node_engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'nodes.db'}")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def node_session(node_engine: Engine) -> Iterator[Session]:
    with SessionLocal(bind=node_engine) as db:
        yield db


@pytest.fixture
def repository(node_session: Session) -> RunRepository:
    repo = RunRepository(node_session)
    repo.create_run(REPO_URL, 42, run_id=RUN_ID)
    return repo
