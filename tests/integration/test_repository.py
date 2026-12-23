from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from issue_solver.core.exceptions import RunNotFoundError
from issue_solver.db.models import Base, RunEvent, RunStatus
from issue_solver.db.repository import RunRepository
from issue_solver.db.session import SessionLocal, create_db_engine

REPO = "https://github.com/owner/repo"


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'repo.db'}")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with SessionLocal(bind=engine) as db:
        yield db


@pytest.fixture
def repo(session: Session) -> RunRepository:
    return RunRepository(session)


def test_create_and_get_run(repo: RunRepository) -> None:
    run = repo.create_run(REPO, 42, test_command="pytest -x", max_retries=5)

    fetched = repo.get_run(run.id)
    assert fetched.repo_url == REPO
    assert fetched.status == RunStatus.QUEUED
    assert fetched.test_command == "pytest -x"
    assert fetched.max_retries == 5


def test_create_run_with_explicit_id(repo: RunRepository) -> None:
    run = repo.create_run(REPO, 1, run_id="11111111-1111-1111-1111-111111111111")

    assert repo.get_run("11111111-1111-1111-1111-111111111111").id == run.id


def test_get_missing_run_raises(repo: RunRepository) -> None:
    with pytest.raises(RunNotFoundError):
        repo.get_run("does-not-exist")


def test_update_run_persists_across_sessions(repo: RunRepository, engine: Engine) -> None:
    run = repo.create_run(REPO, 42)
    repo.update_run(
        run.id,
        status=RunStatus.AWAITING_APPROVAL,
        root_cause="off-by-one",
        diff_patch="--- a\n+++ b\n",
        test_passed=True,
        retry_count=1,
    )

    with SessionLocal(bind=engine) as other:
        fetched = RunRepository(other).get_run(run.id)
    assert fetched.status == "awaiting_approval"
    assert fetched.root_cause == "off-by-one"
    assert fetched.test_passed is True
    assert fetched.retry_count == 1


def test_update_run_rejects_unknown_and_immutable_fields(repo: RunRepository) -> None:
    run = repo.create_run(REPO, 42)

    with pytest.raises(ValueError, match="repo_url"):
        repo.update_run(run.id, repo_url="https://github.com/evil/repo")
    assert repo.get_run(run.id).repo_url == REPO


def test_update_run_rejects_invalid_status(repo: RunRepository) -> None:
    run = repo.create_run(REPO, 42)

    with pytest.raises(ValueError):
        repo.update_run(run.id, status="bogus")
    assert repo.get_run(run.id).status == RunStatus.QUEUED


def test_update_missing_run_raises(repo: RunRepository) -> None:
    with pytest.raises(RunNotFoundError):
        repo.update_run("missing", status=RunStatus.RUNNING)


def test_update_run_redacts_secrets_in_output(repo: RunRepository) -> None:
    run = repo.create_run(REPO, 42)

    repo.update_run(run.id, test_output="auth ghp_abcdEFGH1234567890 failed", error_message="x")

    fetched = repo.get_run(run.id)
    assert fetched.test_output == "auth ***REDACTED*** failed"


def test_list_runs_filters_and_paginates(repo: RunRepository) -> None:
    ids = [repo.create_run(REPO, n).id for n in range(1, 6)]
    repo.update_run(ids[0], status=RunStatus.FAILED)
    repo.update_run(ids[1], status=RunStatus.FAILED)

    everything, total = repo.list_runs()
    assert total == 5
    assert len(everything) == 5

    failed, failed_total = repo.list_runs(status="failed")
    assert failed_total == 2
    assert {r.id for r in failed} == {ids[0], ids[1]}

    page, page_total = repo.list_runs(limit=2, offset=4)
    assert page_total == 5
    assert len(page) == 1


def test_add_event_and_redaction(repo: RunRepository) -> None:
    run = repo.create_run(REPO, 42)

    event = repo.add_event(run.id, "fetch_issue", "completed", "used sk-ant-abc123 to fetch")

    assert event.id is not None
    assert event.message == "used ***REDACTED*** to fetch"
    assert [e.node_name for e in repo.get_run(run.id).events] == ["fetch_issue"]


def test_add_event_for_missing_run_raises(repo: RunRepository) -> None:
    with pytest.raises(RunNotFoundError):
        repo.add_event("missing", "n", "started", "m")


def test_record_approval(repo: RunRepository) -> None:
    run = repo.create_run(REPO, 42)

    approval = repo.record_approval(run.id, True, "alice", "looks good")

    assert approval.approved is True
    stored = repo.get_run(run.id).approvals
    assert [(a.reviewer, a.comment) for a in stored] == [("alice", "looks good")]


def test_record_approval_for_missing_run_raises(repo: RunRepository) -> None:
    with pytest.raises(RunNotFoundError):
        repo.record_approval("missing", False, "bob")


def test_list_events_and_approvals_are_ordered_and_scoped_to_the_run(
    repo: RunRepository,
) -> None:
    first = repo.create_run(REPO, 1)
    second = repo.create_run(REPO, 2)
    repo.add_event(first.id, "a", "started", "one")
    repo.add_event(second.id, "x", "started", "other run")
    repo.add_event(first.id, "a", "completed", "two")
    repo.record_approval(first.id, True, "alice")
    repo.record_approval(second.id, False, "bob")

    assert [e.message for e in repo.list_events(first.id)] == ["one", "two"]
    assert [a.reviewer for a in repo.list_approvals(first.id)] == ["alice"]
    assert [a.reviewer for a in repo.list_approvals(second.id)] == ["bob"]


def test_list_methods_see_rows_added_after_the_relationship_was_first_loaded(
    repo: RunRepository,
) -> None:
    # run.approvals / run.events are cached by SQLAlchemy after the first read. The graph reads
    # approvals before AND after recording one, so the list methods must query fresh.
    run = repo.create_run(REPO, 1)
    assert run.approvals == [] and run.events == []  # loads and caches both relationships

    repo.record_approval(run.id, True, "alice")
    repo.add_event(run.id, "n", "started", "m")

    assert run.approvals == []  # the cached relationship is stale, as expected
    assert len(repo.list_approvals(run.id)) == 1
    assert len(repo.list_events(run.id)) == 1


def test_list_methods_raise_for_a_missing_run(repo: RunRepository) -> None:
    with pytest.raises(RunNotFoundError):
        repo.list_events("missing")
    with pytest.raises(RunNotFoundError):
        repo.list_approvals("missing")


def test_failed_commit_rolls_back(
    repo: RunRepository, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = repo.create_run(REPO, 42)

    def boom() -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(session, "commit", boom)
    with pytest.raises(RuntimeError):
        repo.add_event(run.id, "n", "started", "m")
    monkeypatch.undo()

    assert session.scalars(select(RunEvent)).all() == []
