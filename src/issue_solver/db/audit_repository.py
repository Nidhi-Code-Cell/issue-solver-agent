"""The audit log: who did what, and when (TASK-023).

Writing an entry never stops the action it describes. If the database refuses the write, that is
logged loudly and the action goes on: a person's approved pull request must not be lost because a
log row could not be saved. Every entry is also written to the application log, so a failed write
still leaves a trace somewhere.
"""

import logging
import re
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from issue_solver.core.logging import SecretRedactor
from issue_solver.db.models import AuditEntry

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("issue_solver.audit")

MAX_DETAIL_CHARS = 1_000
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")  # newlines too: one entry must stay one line in a log


class AuditAction(StrEnum):
    """Everything that is recorded. The value is what is stored and shown."""

    SIGNED_IN = "auth.signed_in"
    SIGN_IN_REFUSED = "auth.sign_in_refused"
    SIGNED_OUT = "auth.signed_out"
    RUN_CREATED = "run.created"
    RUN_APPROVED = "run.approved"
    RUN_REJECTED = "run.rejected"
    RUN_CANCELLED = "run.cancelled"


def clean_detail(text: str | None) -> str | None:
    """One line, secrets removed, shortened. Untrusted text must not forge a log line."""
    if not text:
        return None
    flattened = _CONTROL.sub(" ", SecretRedactor().redact(text)).strip()
    if len(flattened) > MAX_DETAIL_CHARS:
        flattened = flattened[: MAX_DETAIL_CHARS - 1] + "…"
    return flattened or None


class AuditRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def record(
        self,
        action: AuditAction,
        *,
        actor_login: str,
        actor_user_id: str | None = None,
        run_id: str | None = None,
        detail: str | None = None,
    ) -> None:
        """Add an entry. Never raises."""
        cleaned = clean_detail(detail)
        audit_logger.info(
            "audit action=%s actor=%s run=%s%s",
            action.value,
            _CONTROL.sub(" ", actor_login)[:64],
            run_id or "-",
            f" detail={cleaned}" if cleaned else "",
        )
        try:
            self._session.add(
                AuditEntry(
                    actor_user_id=actor_user_id,
                    actor_login=_CONTROL.sub(" ", actor_login)[:64],
                    action=action.value,
                    run_id=run_id,
                    detail=cleaned,
                )
            )
            self._session.commit()
        except Exception:
            self._session.rollback()
            logger.exception("Could not write the audit entry %s for run %s", action.value, run_id)

    def list_entries(
        self, *, actor_user_id: str | None, limit: int = 50, offset: int = 0
    ) -> tuple[list[AuditEntry], int]:
        """Newest first, with the total. With ``actor_user_id`` only that person's own entries.

        ``None`` means "no sign-in" (local mode): every entry, since there is only the operator.
        """
        query = select(AuditEntry)
        count = select(func.count()).select_from(AuditEntry)
        if actor_user_id is not None:
            query = query.where(AuditEntry.actor_user_id == actor_user_id)
            count = count.where(AuditEntry.actor_user_id == actor_user_id)
        page = query.order_by(AuditEntry.id.desc()).limit(limit).offset(offset)
        return list(self._session.scalars(page)), int(self._session.scalar(count) or 0)

    def entries_for_run(self, run_id: str) -> list[AuditEntry]:
        """Everything recorded about one run, oldest first."""
        query = select(AuditEntry).where(AuditEntry.run_id == run_id).order_by(AuditEntry.id)
        return list(self._session.scalars(query))

    def count_all(self) -> int:
        return int(self._session.scalar(select(func.count()).select_from(AuditEntry)) or 0)


__all__ = ["AuditAction", "AuditRepository", "clean_detail"]
