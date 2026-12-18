from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from issue_solver.core.config import get_settings
from issue_solver.db import session as session_module
from issue_solver.db.models import Base, HumanApproval, RunEvent, RunStatus, SolveRun
from issue_solver.db.session import SessionLocal, create_db_engine, get_db


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'nested' / 'test.db'}")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with SessionLocal(bind=engine) as db:
        yield db


def _make_run() -> SolveRun:
    return SolveRun(
        repo_url="https://github.com/owner/repo", issue_number=42, test_command="pytest"
    )


def test_create_and_query_run_with_defaults(session: Session) -> None:
    run = _make_run()
    session.add(run)
    session.commit()

    fetched = session.scalars(select(SolveRun).where(SolveRun.issue_number == 42)).one()
    assert len(fetched.id) == 36
    assert fetched.status == RunStatus.QUEUED
    assert fetched.retry_count == 0
    assert fetched.max_retries == 3
    assert fetched.created_at is not None
    assert fetched.updated_at is not None
    assert fetched.test_passed is None


def test_update_run_changes_fields_and_updated_at(session: Session) -> None:
    run = _make_run()
    session.add(run)
    session.commit()
    session.refresh(run)  # reload so both timestamps come back from SQLite the same way
    created_updated_at = run.updated_at

    run.status = RunStatus.AWAITING_APPROVAL
    run.diff_patch = "--- a\n+++ b\n"
    run.test_passed = True
    session.commit()

    session.expire_all()
    fetched = session.get(SolveRun, run.id)
    assert fetched is not None
    assert fetched.status == "awaiting_approval"
    assert fetched.test_passed is True
    assert fetched.updated_at >= created_updated_at


def test_run_has_events_and_approvals(session: Session) -> None:
    run = _make_run()
    run.events.append(RunEvent(node_name="fetch_issue", event_type="started", message="go"))
    run.events.append(RunEvent(node_name="fetch_issue", event_type="completed", message="done"))
    run.approvals.append(HumanApproval(approved=True, reviewer="alice", comment="ok"))
    session.add(run)
    session.commit()

    session.expire_all()
    fetched = session.get(SolveRun, run.id)
    assert fetched is not None
    assert [e.event_type for e in fetched.events] == ["started", "completed"]
    assert fetched.events[0].run is fetched
    assert fetched.approvals[0].reviewer == "alice"
    assert fetched.approvals[0].approved is True


def test_event_requires_existing_run(session: Session) -> None:
    session.add(RunEvent(run_id="missing", node_name="n", event_type="started", message="m"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_approval_requires_existing_run(session: Session) -> None:
    session.add(HumanApproval(run_id="missing", approved=False, reviewer="bob"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_deleting_run_cascades_to_children(session: Session) -> None:
    run = _make_run()
    run.events.append(RunEvent(node_name="n", event_type="started", message="m"))
    run.approvals.append(HumanApproval(approved=True, reviewer="alice"))
    session.add(run)
    session.commit()

    session.delete(run)
    session.commit()

    assert session.scalars(select(RunEvent)).all() == []
    assert session.scalars(select(HumanApproval)).all() == []


def test_get_db_yields_session_and_closes_it(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "get_engine", lambda: engine)

    generator = get_db()
    db = next(generator)
    assert db.execute(select(1)).scalar_one() == 1
    with pytest.raises(StopIteration):
        next(generator)


def test_get_engine_uses_settings_database_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'cfg.db'}")
    get_settings.cache_clear()
    session_module.get_engine.cache_clear()
    try:
        engine = session_module.get_engine()
        assert engine.url.database == str(tmp_path / "cfg.db")
        engine.dispose()
    finally:
        get_settings.cache_clear()
        session_module.get_engine.cache_clear()


def test_postgres_engine_is_created_lazily_without_a_server() -> None:
    # create_engine does not connect until first use, so no live PostgreSQL is needed.
    engine = create_db_engine("postgresql+psycopg://user:pass@localhost:5432/issue_solver")

    assert engine.dialect.name == "postgresql"
    assert engine.pool._pre_ping is True  # type: ignore[attr-defined]
    engine.dispose()
