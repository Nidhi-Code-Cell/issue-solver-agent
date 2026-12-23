"""Run endpoints: submit a GitHub issue, list runs, inspect one run and its event log."""

from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Path, Query

from issue_solver.api.dependencies import ExecutorDep, RepositoryDep
from issue_solver.api.schemas import (
    CreateRunRequest,
    RunCreatedResponse,
    RunDetail,
    RunEventItem,
    RunEventsResponse,
    RunListResponse,
    RunSummary,
)
from issue_solver.db.models import RunStatus

router = APIRouter(prefix="/api/v1/runs", tags=["runs"])

RunId = Annotated[str, Path(min_length=1, max_length=64, description="The run's UUID")]
NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "No run with this id"}}


@router.post("", status_code=202, response_model=RunCreatedResponse)
def submit_run(
    body: CreateRunRequest,
    background_tasks: BackgroundTasks,
    repository: RepositoryDep,
    executor: ExecutorDep,
) -> RunCreatedResponse:
    """Store a new run as ``queued`` and start solving it in the background."""
    run = repository.create_run(
        body.repo_url,
        body.issue_number,
        test_command=body.test_command,
        max_retries=body.max_retries,
    )
    background_tasks.add_task(executor.execute, run.id)
    return RunCreatedResponse.from_run(run)


@router.get("", response_model=RunListResponse)
def list_runs(
    repository: RepositoryDep,
    status: RunStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RunListResponse:
    """Newest first, optionally filtered by status, with the total number of matches."""
    runs, total = repository.list_runs(
        status=status.value if status else None, limit=limit, offset=offset
    )
    return RunListResponse(items=[RunSummary.from_run(run) for run in runs], total=total)


@router.get("/{run_id}", response_model=RunDetail, responses=NOT_FOUND)
def get_run(run_id: RunId, repository: RepositoryDep) -> RunDetail:
    """Everything known about a run: diagnosis, plan, diff and the latest test output."""
    return RunDetail.from_run(repository.get_run(run_id))


@router.get("/{run_id}/events", response_model=RunEventsResponse, responses=NOT_FOUND)
def get_run_events(run_id: RunId, repository: RepositoryDep) -> RunEventsResponse:
    """The run's audit log, oldest first."""
    events = repository.list_events(run_id)  # raises RunNotFoundError (404) for an unknown run
    return RunEventsResponse(
        run_id=run_id, events=[RunEventItem.from_event(event) for event in events]
    )
