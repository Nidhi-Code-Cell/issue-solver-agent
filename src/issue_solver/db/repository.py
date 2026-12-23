"""Persistence operations for solve runs, audit events and human approvals."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import func, select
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
    ) -> SolveRun:
        run = SolveRun(
            repo_url=repo_url,
            issue_number=issue_number,
            test_command=test_command,
            max_retries=max_retries,
        )
        if run_id is not None:
            run.id = run_id
        with self._transaction():
            self._session.add(run)
        return run

    def get_run(self, run_id: str) -> SolveRun:
        run = self._session.get(SolveRun, run_id)
        if run is None:
            raise RunNotFoundError(f"Run not found: {run_id}")
        return run

    def list_runs(
        self, status: str | None = None, limit: int = 20, offset: int = 0
    ) -> tuple[list[SolveRun], int]:
        """Return one page (newest first) and the total number of matching runs."""
        query = select(SolveRun)
        count_query = select(func.count()).select_from(SolveRun)
        if status is not None:
            query = query.where(SolveRun.status == status)
            count_query = count_query.where(SolveRun.status == status)
        page = query.order_by(SolveRun.created_at.desc(), SolveRun.id).limit(limit).offset(offset)
        return list(self._session.scalars(page)), self._session.scalar(count_query) or 0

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

        run = self.get_run(run_id)
        with self._transaction():
            for name, value in fields.items():
                setattr(run, name, value)
        return run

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
