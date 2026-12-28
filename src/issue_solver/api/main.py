"""The FastAPI application.

Run it with ``uvicorn issue_solver.api.main:app`` (bind to 127.0.0.1: the MVP has no
authentication, by design; see PROJECT_BRIEF.md non-goals). Apply the database schema first with
``alembic upgrade head``.

Nothing heavy happens at import time. The database engine, checkpointer and executor are created
when the server starts (``lifespan``) and stored on ``app.state``, so every app instance, including
the ones tests create, owns its own services.
"""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langgraph.checkpoint.base import BaseCheckpointSaver
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from issue_solver import __version__
from issue_solver.api.executor import GraphRunExecutor, RunExecutor, build_node_deps
from issue_solver.api.routes import auth, health, runs
from issue_solver.core.config import Settings, get_settings
from issue_solver.core.crypto import TokenCipher
from issue_solver.core.exceptions import RunNotFoundError
from issue_solver.core.logging import configure_logging
from issue_solver.db.checkpointer import create_checkpointer
from issue_solver.db.session import SessionLocal, create_db_engine
from issue_solver.github.workspace import WorkspaceManager
from issue_solver.sandbox.runner import docker_is_available

logger = logging.getLogger(__name__)

DESCRIPTION = (
    "Submit a GitHub issue; the agent investigates, patches, tests the fix in a Docker sandbox "
    "and pauses for human approval before opening a pull request. It never merges."
)


def _setup_checkpointer(saver: BaseCheckpointSaver[str]) -> None:
    """Create the checkpoint tables if the saver has any (required once for PostgreSQL)."""
    setup = getattr(saver, "setup", None)
    if not callable(setup):
        return
    try:
        setup()
    except Exception:
        # Stay up so /health can report the problem; runs will fail with a clear error.
        logger.exception("Could not initialize the checkpointer")


def _close_checkpointer(saver: BaseCheckpointSaver[str]) -> None:
    connection = getattr(saver, "conn", None)
    close = getattr(connection, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            logger.debug("Checkpointer connection was already closed", exc_info=True)


def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    executor: RunExecutor | None = None,
    checkpointer: BaseCheckpointSaver[str] | None = None,
    docker_check: Callable[[], bool] | None = None,
    configure_logs: bool = True,
) -> FastAPI:
    """Build the app. Every argument is optional and exists so tests can inject fakes."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resolved = settings or get_settings()
        if configure_logs:
            configure_logging(resolved)
        db_engine = engine or create_db_engine(resolved.database_url)
        saver = checkpointer or create_checkpointer(resolved)
        _setup_checkpointer(saver)

        def session_factory() -> Session:
            return SessionLocal(bind=db_engine)

        app.state.settings = resolved
        app.state.session_factory = session_factory
        app.state.checkpointer = saver
        app.state.cipher = (
            TokenCipher(resolved.token_encryption_key.get_secret_value())
            if resolved.auth_mode == "github" and resolved.token_encryption_key
            else None
        )
        app.state.docker_check = docker_check or docker_is_available
        app.state.executor = executor or GraphRunExecutor(
            session_factory,
            lambda repository, user_id: build_node_deps(resolved, repository, user_id),
            saver,
            # Built on demand: creating a WorkspaceManager creates its folder on disk.
            lambda run_id: WorkspaceManager(resolved.workspace_root).cleanup(run_id),
        )
        try:
            yield
        finally:
            if engine is None:
                db_engine.dispose()
            if checkpointer is None:
                _close_checkpointer(saver)

    app = FastAPI(
        title="GitHub Issue Solver AI Agent",
        version=__version__,
        description=DESCRIPTION,
        lifespan=lifespan,
    )

    configured = settings or get_settings()
    if (
        configured.cors_origins
    ):  # the web UI is on another origin than the API, so browsers ask first
        app.add_middleware(
            CORSMiddleware,
            allow_origins=configured.cors_origins,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type"],
            # The web UI sends cookies, because it cannot know the mode before it asks /auth/me,
            # and a browser refuses a credentialed request unless this is on. It only ever applies
            # to the origins named above (never "*", which the settings refuse). In local mode no
            # cookie means anything, so allowing them grants nothing.
            allow_credentials=True,
        )

    @app.exception_handler(RunNotFoundError)
    async def run_not_found(_request: Request, exc: RunNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(runs.router)
    return app


app = create_app()
