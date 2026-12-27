"""Run endpoints: submit a GitHub issue, list runs, inspect a run, approve or cancel it."""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Query

from issue_solver.api.auth import PrincipalDep, csrf_guard
from issue_solver.api.dependencies import ExecutorDep, RepositoryDep, SettingsDep
from issue_solver.api.schemas import (
    ApprovalResponse,
    ApproveRequest,
    CancelResponse,
    CreateRunRequest,
    RunCreatedResponse,
    RunDetail,
    RunEventItem,
    RunEventsResponse,
    RunListResponse,
    RunSummary,
)
from issue_solver.core.config import Settings
from issue_solver.core.exceptions import SandboxError
from issue_solver.db.models import RunStatus
from issue_solver.sandbox.runner import validate_image

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/runs", tags=["runs"], dependencies=[Depends(csrf_guard)])

RunId = Annotated[str, Path(min_length=1, max_length=64, description="The run's UUID")]
NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "No run with this id"}}
CONFLICT: dict[int | str, dict[str, Any]] = {
    **NOT_FOUND,
    409: {"description": "The run is not in a state that allows this action"},
}
CANCELLABLE = [RunStatus.QUEUED, RunStatus.RUNNING]
API_NODE = "api"


def _check_sandbox_options(body: CreateRunRequest, settings: Settings) -> None:
    """Refuse a run that asks for something this server is not set up to do.

    Found out here, at submit time, rather than minutes later as a failed run.
    """
    try:
        if body.sandbox_image is not None:
            validate_image(body.sandbox_image, settings)
        if body.setup_command is not None and not settings.sandbox_setup_enabled:
            raise SandboxError(
                "setup_command is disabled on this server. Set SANDBOX_SETUP_ENABLED=true "
                "in .env and restart it to allow dependency installs (see SECURITY.md)."
            )
    except SandboxError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("", status_code=202, response_model=RunCreatedResponse)
def submit_run(
    body: CreateRunRequest,
    background_tasks: BackgroundTasks,
    repository: RepositoryDep,
    executor: ExecutorDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> RunCreatedResponse:
    """Store a new run as ``queued`` and start solving it in the background."""
    _check_sandbox_options(body, settings)
    run = repository.create_run(
        body.repo_url,
        body.issue_number,
        test_command=body.test_command,
        max_retries=body.max_retries,
        sandbox_image=body.sandbox_image,
        setup_command=body.setup_command,
        user_id=principal.user_id,
    )
    background_tasks.add_task(executor.execute, run.id)
    return RunCreatedResponse.from_run(run)


@router.get("", response_model=RunListResponse)
def list_runs(
    repository: RepositoryDep,
    principal: PrincipalDep,
    status: RunStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RunListResponse:
    """Newest first, optionally filtered by status, with the total number of matches."""
    runs, total = repository.list_runs(
        status=status.value if status else None,
        limit=limit,
        offset=offset,
        owner_id=principal.user_id,
    )
    return RunListResponse(items=[RunSummary.from_run(run) for run in runs], total=total)


@router.get("/{run_id}", response_model=RunDetail, responses=NOT_FOUND)
def get_run(run_id: RunId, repository: RepositoryDep, principal: PrincipalDep) -> RunDetail:
    """Everything known about a run: diagnosis, plan, diff and the latest test output."""
    return RunDetail.from_run(repository.get_owned_run(run_id, principal.user_id))


@router.get("/{run_id}/events", response_model=RunEventsResponse, responses=NOT_FOUND)
def get_run_events(
    run_id: RunId, repository: RepositoryDep, principal: PrincipalDep
) -> RunEventsResponse:
    """The run's audit log, oldest first."""
    repository.get_owned_run(run_id, principal.user_id)  # 404 for an unknown or foreign run
    events = repository.list_events(run_id)
    return RunEventsResponse(
        run_id=run_id, events=[RunEventItem.from_event(event) for event in events]
    )


def _conflict(message: str) -> HTTPException:
    return HTTPException(status_code=409, detail=message)


@router.post("/{run_id}/approve", response_model=ApprovalResponse, responses=CONFLICT)
def approve_run(
    run_id: RunId,
    body: ApproveRequest,
    repository: RepositoryDep,
    executor: ExecutorDep,
    principal: PrincipalDep,
) -> ApprovalResponse:
    """Give the run's paused workflow a human decision, then wait for what follows.

    Approving opens the pull request (never merges it); rejecting ends the run. The answer is
    ``200`` either way, with ``status`` ``completed``, ``rejected`` or ``failed``. A failed pull
    request is reported in ``error_message`` (and ``branch_name``, if the branch was pushed).

    With sign-in the reviewer is always the signed-in account: the ``reviewer`` in the body is
    ignored, so a decision cannot be recorded under somebody else's name.
    """
    run = repository.get_owned_run(run_id, principal.user_id, refresh=True)
    if run.status != RunStatus.AWAITING_APPROVAL.value:
        raise _conflict(f"Run is '{run.status}', not awaiting approval")
    # Claim the run atomically. If two requests arrive together, exactly one gets past this line.
    if not repository.transition_status(run_id, [RunStatus.AWAITING_APPROVAL], RunStatus.RUNNING):
        raise _conflict("Another request is already deciding this run")

    answer = body.model_dump()
    if principal.mode == "github":
        answer["reviewer"] = principal.login
    outcome = executor.resume(run_id, answer)
    if outcome != "finished":
        # The decision was not applied: hand the run back so the reviewer can try again.
        repository.transition_status(run_id, [RunStatus.RUNNING], RunStatus.AWAITING_APPROVAL)
        if outcome == "not_paused":
            raise _conflict("The run is not waiting at the approval step yet; try again shortly")
        raise HTTPException(
            status_code=500,
            detail="The workflow did not accept the decision; the run is still waiting",
        )
    return ApprovalResponse.from_run(repository.get_run(run_id, refresh=True))


@router.post("/{run_id}/cancel", response_model=CancelResponse, responses=CONFLICT)
def cancel_run(
    run_id: RunId, repository: RepositoryDep, executor: ExecutorDep, principal: PrincipalDep
) -> CancelResponse:
    """Cancel a queued or running run and delete its cloned repository.

    Cancellation is cooperative: a step that is already running finishes, then the run stops
    before the next one. A run waiting for approval is not cancelled here: reject it instead
    (``approve`` with ``approved: false``).
    """
    run = repository.get_owned_run(run_id, principal.user_id, refresh=True)
    if run.status == RunStatus.AWAITING_APPROVAL.value:
        raise _conflict("Run is awaiting approval; reject it with approved=false instead")
    if run.status not in {s.value for s in CANCELLABLE}:
        raise _conflict(f"Run is '{run.status}' and can no longer be cancelled")
    if not repository.transition_status(run_id, CANCELLABLE, RunStatus.CANCELLED):
        current = repository.get_run(run_id, refresh=True).status
        raise _conflict(f"Run is '{current}' and can no longer be cancelled")

    repository.add_event(run_id, API_NODE, "cancelled", "Run cancelled by request")
    try:
        executor.discard_workspace(run_id)
    except Exception:
        # The run is cancelled either way; a leftover folder must not turn that into an error.
        logger.warning("Could not delete the workspace of cancelled run %s", run_id, exc_info=True)
    return CancelResponse(run_id=run_id, status=RunStatus.CANCELLED.value)
