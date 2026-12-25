"""FastAPI dependencies: the per-request repository and the app-level services.

Services live on ``app.state`` (set up in ``main.lifespan``), so each app instance, including
the ones created in tests, owns its own database engine, executor and checkpointer.
"""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request

from issue_solver.api.executor import RunExecutor
from issue_solver.core.config import Settings
from issue_solver.db.repository import RunRepository


def get_repository(request: Request) -> Iterator[RunRepository]:
    """One repository (and database session) per request, always closed afterwards."""
    with request.app.state.session_factory() as session:
        yield RunRepository(session)


def get_executor(request: Request) -> RunExecutor:
    executor: RunExecutor = request.app.state.executor
    return executor


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


RepositoryDep = Annotated[RunRepository, Depends(get_repository)]
ExecutorDep = Annotated[RunExecutor, Depends(get_executor)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
