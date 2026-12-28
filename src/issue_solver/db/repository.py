"""Persistence operations for solve runs, audit events and human approvals."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any, cast

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.orm import Session

from issue_solver.core.exceptions import RunNotFoundError
from issue_solver.core.logging import SecretRedactor
from issue_solver.db.models import HumanApproval, RunEvent, RunStatus, SolveRun

# Columns a caller may change after creation (identity and config columns are immutable).
UPDATABLE_FIELDS = frozenset(
    {
        "issue_title",
        "status",
        "root_cause",
        "implementation_plan",
        "diff_patch",
        "test_passed",
        "test_output",
        "retry_count",
        "branch_name",
        "pr_url",
        "error_message",
    }
)

# Free-text columns that may contain tool or test output; scrubbed before storing.
_REDACTED_FIELDS = frozenset({"test_output", "error_message"})


class RunRepository:
    """Thin data-access layer. Every write is one transaction: committed or rolled back."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._redactor = SecretRedactor()

    @property
    def session(self) -> Session:
        """The database session, for repositories that must share this request's transaction."""
        return self._session

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        try:
            yield
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise

    def create_run(
        self,
        repo_url: str,
        issue_number: int,
        test_command: str = "pytest",
        max_retries: int = 3,
        run_id: str | None = None,
        sandbox_image: str | None = None,
        setup_command: str | None = None,
        user_id: str | None = None,
    ) -> SolveRun:
        run = SolveRun(
            user_id=user_id,
            repo_url=repo_url,
            issue_number=issue_number,
            test_command=test_command,
            max_retries=max_retries,
            sandbox_image=sandbox_image,
            setup_command=setup_command,
        )
        if run_id is not None:
            run.id = run_id
        with self._transaction():
            self._session.add(run)
        return run

    def get_run(self, run_id: str, *, refresh: bool = False) -> SolveRun:
        """Fetch a run. ``refresh=True`` re-reads the row, so changes committed by another
        session (the graph runs on its own) are not hidden by this session's cache.
        """
        run = self._session.get(SolveRun, run_id, populate_existing=refresh)
        if run is None:
            raise RunNotFoundError(f"Run not found: {run_id}")
        return run

    def get_owned_run(
        self, run_id: str, owner_id: str | None, *, refresh: bool = False
    ) -> SolveRun:
        """Like ``get_run``, but a run that belongs to someone else is reported as not found.

        ``owner_id=None`` means "no sign-in" (local mode) and allows any run. A run that exists but
        is not the caller's raises the same error as one that does not exist, so a stranger cannot
        tell the two apart.
        """
        run = self.get_run(run_id, refresh=refresh)
        if owner_id is not None and run.user_id != owner_id:
            raise RunNotFoundError(f"Run not found: {run_id}")
        return run

    def list_runs(
        self,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
        owner_id: str | None = None,
    ) -> tuple[list[SolveRun], int]:
        """Return one page (newest first) and the total number of matching runs.

        With ``owner_id`` only that user's runs are listed and counted.
        """
        query = select(SolveRun)
        count_query = select(func.count()).select_from(SolveRun)
        if status is not None:
            query = query.where(SolveRun.status == status)
            count_query = count_query.where(SolveRun.status == status)
        if owner_id is not None:
            query = query.where(SolveRun.user_id == owner_id)
            count_query = count_query.where(SolveRun.user_id == owner_id)
        page = query.order_by(SolveRun.created_at.desc(), SolveRun.id).limit(limit).offset(offset)
        return list(self._session.scalars(page)), self._session.scalar(count_query) or 0

    def count_runs(
        self,
        *,
        owner_id: str | None = None,
        statuses: Sequence[RunStatus | str] | None = None,
        since: datetime | None = None,
    ) -> int:
        """How many runs match. Used for quotas, so it counts in the database, not in Python."""
        query = select(func.count()).select_from(SolveRun)
        if owner_id is not None:
            query = query.where(SolveRun.user_id == owner_id)
        if statuses is not None:
            query = query.where(SolveRun.status.in_([RunStatus(s).value for s in statuses]))
        if since is not None:
            query = query.where(SolveRun.created_at >= since)
        return int(self._session.scalar(query) or 0)

    def oldest_run_time(self, *, owner_id: str, since: datetime) -> datetime | None:
        """When the owner's earliest run since ``since`` was created (for "try again at...")."""
        query = select(func.min(SolveRun.created_at)).where(
            SolveRun.user_id == owner_id, SolveRun.created_at >= since
        )
        return self._session.scalar(query)

    def fail_orphaned_runs(self, message: str) -> list[str]:
        """Mark every run that was queued or running as failed, and return their ids.

        Runs execute on this process's own threads, so when the process starts nothing can still be
        working on them: they were cut off by a restart and can never finish. Left alone they
        would count against quotas for ever. Runs waiting for a decision are not touched; their
        state is saved and the decision can still be given.
        """
        stuck = select(SolveRun.id).where(
            SolveRun.status.in_([RunStatus.QUEUED.value, RunStatus.RUNNING.value])
        )
        run_ids = list(self._session.scalars(stuck))
        for run_id in run_ids:
            self.add_event(run_id, "executor", "failed", message)
            self.update_run(run_id, status=RunStatus.FAILED, error_message=message)
        return run_ids

    def update_run(self, run_id: str, **fields: Any) -> SolveRun:
        """Update allowed columns atomically; unknown fields or statuses raise ``ValueError``."""
        unknown = set(fields) - UPDATABLE_FIELDS
        if unknown:
            raise ValueError(f"Cannot update fields: {sorted(unknown)}")
        if "status" in fields:
            fields["status"] = RunStatus(fields["status"]).value
        for name in _REDACTED_FIELDS & fields.keys():
            if isinstance(fields[name], str):
                fields[name] = self._redactor.redact(fields[name])

        run = self.get_run(run_id, refresh=True)
        with self._transaction():
            if "status" in fields:
                # Decided inside the UPDATE itself, not by a Python check beforehand: a
                # cancel that lands between a read and this write must not be overwritten.
                self._session.execute(
                    update(SolveRun)
                    .where(SolveRun.id == run_id, SolveRun.status != RunStatus.CANCELLED.value)
                    .values(status=fields.pop("status"))
                )
            for name, value in fields.items():
                setattr(run, name, value)
        return self.get_run(run_id, refresh=True)

    def transition_status(
        self,
        run_id: str,
        expected: Sequence[RunStatus | str],
        new: RunStatus | str,
    ) -> bool:
        """Atomically move a run from one of the ``expected`` statuses to ``new``.

        Returns ``False`` (and changes nothing) if the run is in any other status. It is a
        single ``UPDATE ... WHERE status IN (...)``, so when two callers race, exactly one
        wins; use it to claim a run, e.g. for approval or cancellation.
        """
        self.get_run(run_id)  # raises RunNotFoundError for an unknown run
        allowed = [RunStatus(status).value for status in expected]
        statement = (
            update(SolveRun)
            .where(SolveRun.id == run_id, SolveRun.status.in_(allowed))
            .values(status=RunStatus(new).value)
        )
        with self._transaction():
            result = cast("CursorResult[Any]", self._session.execute(statement))
        changed = result.rowcount == 1
        self.get_run(run_id, refresh=True)  # keep this session's copy current
        return changed

    def list_events(self, run_id: str) -> list[RunEvent]:
        """Events of a run, oldest first. Always queried fresh, never from a cached relationship."""
        self.get_run(run_id)
        query = select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.id)
        return list(self._session.scalars(query))

    def list_approvals(self, run_id: str) -> list[HumanApproval]:
        """Human decisions for a run, oldest first. Always queried fresh."""
        self.get_run(run_id)
        query = (
            select(HumanApproval).where(HumanApproval.run_id == run_id).order_by(HumanApproval.id)
        )
        return list(self._session.scalars(query))

    def add_event(self, run_id: str, node_name: str, event_type: str, message: str) -> RunEvent:
        self.get_run(run_id)  # raises RunNotFoundError rather than a raw FK error
        event = RunEvent(
            run_id=run_id,
            node_name=node_name,
            event_type=event_type,
            message=self._redactor.redact(message),
        )
        with self._transaction():
            self._session.add(event)
        return event

    def record_approval(
        self, run_id: str, approved: bool, reviewer: str, comment: str | None = None
    ) -> HumanApproval:
        self.get_run(run_id)
        approval = HumanApproval(
            run_id=run_id, approved=approved, reviewer=reviewer, comment=comment
        )
        with self._transaction():
            self._session.add(approval)
        return approval
