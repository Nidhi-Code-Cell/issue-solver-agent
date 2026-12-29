"""Request and response models of the REST API (see API_CONTRACTS.md)."""

import shlex
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StrictBool,
    ValidationInfo,
    field_validator,
)

from issue_solver.core.exceptions import GitHubClientError
from issue_solver.db.models import AuditEntry, RunEvent, SolveRun
from issue_solver.github.client import parse_repo_url
from issue_solver.sandbox.runner import IMAGE_NAME_PATTERN

MAX_ISSUE_NUMBER = 2_147_483_647  # solve_runs.issue_number is a 32-bit integer
MAX_TEST_COMMAND_CHARS = 256  # solve_runs.test_command is String(256)
MAX_IMAGE_CHARS = 200  # the image-name pattern's limit; solve_runs.sandbox_image is String(256)
MAX_REVIEWER_CHARS = 128  # human_approvals.reviewer is String(128)
MAX_COMMENT_CHARS = 2_000


def _as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; they are UTC. Always serialize with an explicit zone."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


# Serializes as e.g. "2026-12-17T15:30:00Z", whether the value came from SQLite or PostgreSQL.
UtcDatetime = Annotated[
    datetime,
    AfterValidator(_as_utc),
    PlainSerializer(
        lambda value: _as_utc(value).isoformat().replace("+00:00", "Z"),
        return_type=str,
        when_used="json",
    ),
]


class CreateRunRequest(BaseModel):
    """``POST /api/v1/runs`` body. Anything unexpected is rejected with 422."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    repo_url: str
    # strict: JSON `true` must not be read as the integer 1, nor "42" as 42.
    issue_number: int = Field(strict=True, gt=0, le=MAX_ISSUE_NUMBER)
    max_retries: int = Field(default=3, strict=True, ge=1, le=10)
    test_command: str = Field(default="pytest", min_length=1, max_length=MAX_TEST_COMMAND_CHARS)
    # Optional: verify in another image (it must be allowed by the operator) after installing
    # dependencies with setup_command. Both are checked against the settings by the route.
    sandbox_image: str | None = Field(default=None, min_length=1, max_length=MAX_IMAGE_CHARS)
    setup_command: str | None = Field(default=None, min_length=1, max_length=MAX_TEST_COMMAND_CHARS)

    @field_validator("repo_url")
    @classmethod
    def _only_github_repositories(cls, value: str) -> str:
        """Allowlist check from SECURITY.md; stores the canonical ``https://github.com/o/r``."""
        try:
            return parse_repo_url(value).clone_url
        except GitHubClientError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("test_command", "setup_command")
    @classmethod
    def _must_be_a_parsable_command(cls, value: str | None, info: ValidationInfo) -> str | None:
        """The sandbox runs a command as an argument list; reject what it could not parse."""
        if value is None:
            return None
        if "\x00" in value:
            raise ValueError(f"{info.field_name} must not contain NUL characters")
        try:
            parts = shlex.split(value)
        except ValueError as exc:
            raise ValueError(f"{info.field_name} could not be parsed: {exc}") from exc
        if not parts or not parts[0]:
            raise ValueError(f"{info.field_name} must not be empty")
        return value

    @field_validator("sandbox_image")
    @classmethod
    def _must_look_like_an_image_name(cls, value: str | None) -> str | None:
        if value is not None and IMAGE_NAME_PATTERN.fullmatch(value) is None:
            raise ValueError("sandbox_image is not a valid image name")
        return value


class ApproveRequest(BaseModel):
    """``POST /api/v1/runs/{run_id}/approve`` body: a human's decision about the patch.

    ``approved`` must be a real JSON boolean; ``"yes"`` or ``1`` is rejected with 422, so a
    sloppy client can never approve by accident. The same rules apply again inside the graph.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    approved: StrictBool
    reviewer: str = Field(min_length=1, max_length=MAX_REVIEWER_CHARS)
    comment: str | None = Field(default=None, max_length=MAX_COMMENT_CHARS)


class ApprovalResponse(BaseModel):
    """Outcome of a decision. ``status`` is ``completed`` (PR opened), ``rejected`` or ``failed``.

    ``error_message`` is an addition to the documented fields: it explains a ``failed`` outcome
    (for example the pull request could not be opened) and is ``null`` otherwise.
    """

    run_id: str
    status: str
    branch_name: str | None
    pr_url: str | None
    error_message: str | None

    @classmethod
    def from_run(cls, run: SolveRun) -> "ApprovalResponse":
        return cls(
            run_id=run.id,
            status=run.status,
            branch_name=run.branch_name,
            pr_url=run.pr_url,
            error_message=run.error_message,
        )


class CancelResponse(BaseModel):
    run_id: str
    status: str


class MeUser(BaseModel):
    """The signed-in person, as far as the web app needs to show them."""

    login: str
    name: str | None
    avatar_url: str | None


class MeResponse(BaseModel):
    """``GET /auth/me``. ``user`` is ``null`` when nobody is signed in, and in local mode."""

    mode: Literal["local", "github"]
    authenticated: bool
    user: MeUser | None


class SignOutResponse(BaseModel):
    signed_out: bool


class RunCreatedResponse(BaseModel):
    run_id: str
    status: str
    repo_url: str
    issue_number: int
    created_at: UtcDatetime

    @classmethod
    def from_run(cls, run: SolveRun) -> "RunCreatedResponse":
        return cls(
            run_id=run.id,
            status=run.status,
            repo_url=run.repo_url,
            issue_number=run.issue_number,
            created_at=run.created_at,
        )


class RunSummary(BaseModel):
    """One row of ``GET /api/v1/runs``."""

    run_id: str
    repo_url: str
    issue_number: int
    issue_title: str | None
    status: str
    retry_count: int
    pr_url: str | None
    created_at: UtcDatetime
    updated_at: UtcDatetime

    @classmethod
    def from_run(cls, run: SolveRun) -> "RunSummary":
        return cls(
            run_id=run.id,
            repo_url=run.repo_url,
            issue_number=run.issue_number,
            issue_title=run.issue_title,
            status=run.status,
            retry_count=run.retry_count,
            pr_url=run.pr_url,
            created_at=run.created_at,
            updated_at=run.updated_at,
        )


class RunListResponse(BaseModel):
    items: list[RunSummary]
    total: int


class RunDetail(BaseModel):
    """``GET /api/v1/runs/{run_id}``: the full record, including plan, diff and test output."""

    run_id: str
    repo_url: str
    issue_number: int
    issue_title: str | None
    status: str
    root_cause: str | None
    implementation_plan: str | None
    diff_patch: str | None
    test_passed: bool | None
    test_output: str | None
    sandbox_image: str | None
    setup_command: str | None
    retry_count: int
    max_retries: int
    branch_name: str | None
    pr_url: str | None
    error_message: str | None
    created_at: UtcDatetime
    updated_at: UtcDatetime

    @classmethod
    def from_run(cls, run: SolveRun) -> "RunDetail":
        return cls(
            run_id=run.id,
            repo_url=run.repo_url,
            issue_number=run.issue_number,
            issue_title=run.issue_title,
            status=run.status,
            root_cause=run.root_cause,
            implementation_plan=run.implementation_plan,
            diff_patch=run.diff_patch,
            test_passed=run.test_passed,
            test_output=run.test_output,
            sandbox_image=run.sandbox_image,
            setup_command=run.setup_command,
            retry_count=run.retry_count,
            max_retries=run.max_retries,
            branch_name=run.branch_name,
            pr_url=run.pr_url,
            error_message=run.error_message,
            created_at=run.created_at,
            updated_at=run.updated_at,
        )


class RunEventItem(BaseModel):
    id: int
    node_name: str
    event_type: str
    message: str
    created_at: UtcDatetime

    @classmethod
    def from_event(cls, event: RunEvent) -> "RunEventItem":
        return cls(
            id=event.id,
            node_name=event.node_name,
            event_type=event.event_type,
            message=event.message,
            created_at=event.created_at,
        )


class RunEventsResponse(BaseModel):
    run_id: str
    events: list[RunEventItem]


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded", "unavailable"]
    version: str
    database: Literal["connected", "unavailable"]
    docker: Literal["available", "unavailable"]


class AuditItem(BaseModel):
    """One entry of the audit log, as the person it concerns may read it."""

    id: int
    at: UtcDatetime
    action: str
    actor: str
    run_id: str | None
    detail: str | None

    @classmethod
    def from_entry(cls, entry: AuditEntry) -> "AuditItem":
        return cls(
            id=entry.id,
            at=entry.created_at,
            action=entry.action,
            actor=entry.actor_login,
            run_id=entry.run_id,
            detail=entry.detail,
        )


class AuditListResponse(BaseModel):
    items: list[AuditItem]
    total: int
