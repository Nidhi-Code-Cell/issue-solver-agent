"""SQLAlchemy 2.0 models: runs, their events and approvals, and the users who own them."""

import uuid
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class RunStatus(StrEnum):
    """Lifecycle states of a solve run (stored as strings in ``solve_runs.status``)."""

    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    REJECTED = "rejected"
    FAILED = "failed"
    CANCELLED = "cancelled"


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _new_uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    """Declarative base shared by all models (used by Alembic as ``target_metadata``)."""


class User(Base):
    """A person who signed in with GitHub. Their token is stored encrypted, never in clear."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    github_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    login: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str | None] = mapped_column(String(256))
    avatar_url: Mapped[str | None] = mapped_column(String(512))
    github_token_encrypted: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    last_login_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class AuthSession(Base):
    """A signed-in browser. ``id`` is the SHA-256 of the cookie value, never the value itself."""

    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class SolveRun(Base):
    """Lifecycle and latest artifacts of one issue-solving run."""

    __tablename__ = "solve_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    # Whose run this is. NULL for runs made without sign-in (local mode, or older than sign-in).
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    repo_url: Mapped[str] = mapped_column(String(512))
    issue_number: Mapped[int] = mapped_column(Integer)
    issue_title: Mapped[str | None] = mapped_column(String(512))
    status: Mapped[str] = mapped_column(String(32), index=True, default=RunStatus.QUEUED.value)
    root_cause: Mapped[str | None] = mapped_column(Text)
    implementation_plan: Mapped[str | None] = mapped_column(Text)
    diff_patch: Mapped[str | None] = mapped_column(Text)
    test_command: Mapped[str] = mapped_column(String(256))
    sandbox_image: Mapped[str | None] = mapped_column(String(256))
    setup_command: Mapped[str | None] = mapped_column(String(256))
    test_passed: Mapped[bool | None] = mapped_column(Boolean)
    test_output: Mapped[str | None] = mapped_column(Text)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=3)
    branch_name: Mapped[str | None] = mapped_column(String(256))
    pr_url: Mapped[str | None] = mapped_column(String(512))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )

    events: Mapped[list["RunEvent"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="RunEvent.id"
    )
    approvals: Mapped[list["HumanApproval"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="HumanApproval.id"
    )


class RunEvent(Base):
    """Append-only audit record of a graph node transition or key action."""

    __tablename__ = "run_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("solve_runs.id"), index=True)
    node_name: Mapped[str] = mapped_column(String(64))
    event_type: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    run: Mapped[SolveRun] = relationship(back_populates="events")


class HumanApproval(Base):
    """Explicit human decision recorded before a PR is created."""

    __tablename__ = "human_approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("solve_runs.id"), index=True)
    approved: Mapped[bool] = mapped_column(Boolean)
    reviewer: Mapped[str] = mapped_column(String(128))
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    run: Mapped[SolveRun] = relationship(back_populates="approvals")


class AuditEntry(Base):
    """One thing a person did that matters later: signing in, starting a run, approving a patch.

    Append-only: the application only ever adds rows. ``actor_login`` is copied in, and ``run_id``
    is not a foreign key, so an entry still says who did what after the account or the run is
    gone. ``actor_user_id`` is empty for a refused sign-in (no account was created) and in local
    mode (there are no accounts).
    """

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True
    )
    actor_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    actor_login: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(48), index=True)
    run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    detail: Mapped[str | None] = mapped_column(Text)
