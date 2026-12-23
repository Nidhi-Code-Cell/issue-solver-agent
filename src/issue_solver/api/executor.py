"""Runs one issue-solving graph in the background, started by ``POST /api/v1/runs``.

The HTTP request returns ``202`` immediately; ``execute`` then runs on a worker thread. A run
must never fail silently: whatever goes wrong (missing API key, Docker off, a bug) ends with the
run marked ``failed`` and a readable ``error_message``, so ``GET /api/v1/runs/{id}`` explains it.
"""

import logging
from collections.abc import Callable
from typing import Protocol

from langgraph.checkpoint.base import BaseCheckpointSaver
from sqlalchemy.orm import Session

from issue_solver.agent.graph import build_graph, initial_state, thread_config
from issue_solver.agent.llm import get_chat_model
from issue_solver.agent.nodes.common import NodeDeps, short_message
from issue_solver.core.config import Settings, looks_like_placeholder
from issue_solver.core.exceptions import GitHubClientError, IssueSolverError
from issue_solver.db.models import RunStatus
from issue_solver.db.repository import RunRepository
from issue_solver.github.client import GitHubClient
from issue_solver.github.workspace import WorkspaceManager
from issue_solver.sandbox.runner import DockerSandboxRunner

logger = logging.getLogger(__name__)

EXECUTOR_NODE = "executor"
SessionFactory = Callable[[], Session]
DepsFactory = Callable[[RunRepository], NodeDeps]


class RunExecutor(Protocol):
    """Anything that can run a stored run to its next stopping point."""

    def execute(self, run_id: str) -> None: ...


def build_node_deps(settings: Settings, repository: RunRepository) -> NodeDeps:
    """The real collaborators for one run. Raises an actionable error if configuration is missing.

    The GitHub token is checked here, before any work starts: finding out only after a human has
    approved the patch that a pull request cannot be opened would waste the whole run.
    """
    token = settings.github_token.get_secret_value() if settings.github_token else ""
    if not token.strip() or looks_like_placeholder(token):
        raise GitHubClientError(
            "GITHUB_TOKEN is not set (or still the placeholder from .env.example). "
            "Add a real token to your .env file; it is needed to open the pull request."
        )
    return NodeDeps(
        repository=repository,
        github=GitHubClient(token=token),
        workspace=WorkspaceManager(settings.workspace_root),
        llm=get_chat_model(settings),  # raises LLMConfigurationError if the key is missing
        github_token=token,
        sandbox=DockerSandboxRunner(settings),
    )


class GraphRunExecutor:
    """Builds the graph for a run and drives it until it finishes or pauses for approval."""

    def __init__(
        self,
        session_factory: SessionFactory,
        deps_factory: DepsFactory,
        checkpointer: BaseCheckpointSaver[str],
    ) -> None:
        self._session_factory = session_factory
        self._deps_factory = deps_factory
        self._checkpointer = checkpointer

    def execute(self, run_id: str) -> None:
        """Run the graph. Never raises: failures are recorded on the run instead."""
        try:
            with self._session_factory() as session:
                repository = RunRepository(session)
                run = repository.get_run(run_id)
                deps = self._deps_factory(repository)
                graph = build_graph(deps, self._checkpointer)
                graph.invoke(
                    initial_state(
                        run_id=run.id,
                        repo_url=run.repo_url,
                        issue_number=run.issue_number,
                        test_command=run.test_command,
                        max_retries=run.max_retries,
                    ),
                    thread_config(run.id),
                )
        except IssueSolverError as exc:
            self._record_failure(run_id, short_message(exc))
        except Exception as exc:
            logger.exception("Run %s crashed", run_id)
            # Only the type name: an exception's text can contain request details or secrets.
            self._record_failure(run_id, f"Unexpected error: {type(exc).__name__}")

    def _record_failure(self, run_id: str, message: str) -> None:
        """Mark the run failed unless a node already did. Must never raise itself."""
        try:
            with self._session_factory() as session:
                repository = RunRepository(session)
                if repository.get_run(run_id).status == RunStatus.FAILED.value:
                    return  # a node recorded the precise reason; keep it
                repository.add_event(run_id, EXECUTOR_NODE, "failed", message)
                repository.update_run(run_id, status=RunStatus.FAILED, error_message=message)
        except Exception:
            logger.exception("Could not record the failure of run %s", run_id)
