"""Runs one issue-solving graph in the background, started by ``POST /api/v1/runs``.

The HTTP request returns ``202`` immediately; ``execute`` then runs on a worker thread. A run
must never fail silently: whatever goes wrong (missing API key, Docker off, a bug) ends with the
run marked ``failed`` and a readable ``error_message``, so ``GET /api/v1/runs/{id}`` explains it.
"""

import logging
from collections.abc import Callable
from typing import Any, Literal, Protocol

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from sqlalchemy.orm import Session

from issue_solver.agent.graph import build_graph, initial_state, thread_config
from issue_solver.agent.llm import get_chat_model
from issue_solver.agent.nodes.common import NodeDeps, short_message
from issue_solver.core.config import Settings, looks_like_placeholder
from issue_solver.core.crypto import TokenCipher
from issue_solver.core.exceptions import AuthError, GitHubClientError, IssueSolverError
from issue_solver.db.auth_repository import AuthRepository
from issue_solver.db.models import RunStatus
from issue_solver.db.repository import RunRepository
from issue_solver.github.client import GitHubClient
from issue_solver.github.workspace import WorkspaceManager
from issue_solver.sandbox.runner import DockerSandboxRunner

logger = logging.getLogger(__name__)

EXECUTOR_NODE = "executor"
SessionFactory = Callable[[], Session]
DepsFactory = Callable[[RunRepository, str | None], NodeDeps]  # (repository, the run's owner id)
WorkspaceCleaner = Callable[[str], None]

# What happened when a human's answer was handed to a paused run:
#   finished     the run moved on (completed, rejected or failed; the database has the result)
#   not_paused   the graph is not waiting at the approval gate (yet); nothing was changed
#   paused_again the graph did not accept the answer and is waiting again
ResumeOutcome = Literal["finished", "not_paused", "paused_again"]
_APPROVAL_NODE = "await_human_approval"


class RunExecutor(Protocol):
    """Anything that can run a stored run to its next stopping point."""

    def execute(self, run_id: str) -> None: ...

    def resume(self, run_id: str, answer: dict[str, Any]) -> ResumeOutcome: ...

    def discard_workspace(self, run_id: str) -> None: ...


def _run_token(settings: Settings, repository: RunRepository, user_id: str | None) -> str:
    """The GitHub token this run acts with.

    Local mode uses the operator's ``GITHUB_TOKEN``. Sign-in mode uses the run owner's own token and
    *never* falls back to the operator's: a signed-in user must not be able to push with someone
    else's account.
    """
    if settings.auth_mode == "github":
        if user_id is None or settings.token_encryption_key is None:
            raise AuthError(
                "This run has no signed-in owner, so there is no GitHub account to use."
            )
        cipher = TokenCipher(settings.token_encryption_key.get_secret_value())
        return AuthRepository(repository.session, cipher).get_token(user_id)

    token = settings.github_token.get_secret_value() if settings.github_token else ""
    if not token.strip() or looks_like_placeholder(token):
        raise GitHubClientError(
            "GITHUB_TOKEN is not set (or still the placeholder from .env.example). "
            "Add a real token to your .env file; it is needed to open the pull request."
        )
    return token


def build_node_deps(
    settings: Settings, repository: RunRepository, user_id: str | None = None
) -> NodeDeps:
    """The real collaborators for one run. Raises an actionable error if configuration is missing.

    The GitHub token is checked here, before any work starts: finding out only after a human has
    approved the patch that a pull request cannot be opened would waste the whole run.
    """
    token = _run_token(settings, repository, user_id)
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
        workspace_cleaner: WorkspaceCleaner,
    ) -> None:
        self._session_factory = session_factory
        self._deps_factory = deps_factory
        self._checkpointer = checkpointer
        self._workspace_cleaner = workspace_cleaner

    def execute(self, run_id: str) -> None:
        """Run the graph. Never raises: failures are recorded on the run instead."""
        try:
            with self._session_factory() as session:
                repository = RunRepository(session)
                run = repository.get_run(run_id)
                deps = self._deps_factory(repository, run.user_id)
                graph = build_graph(deps, self._checkpointer)
                graph.invoke(
                    initial_state(
                        run_id=run.id,
                        repo_url=run.repo_url,
                        issue_number=run.issue_number,
                        test_command=run.test_command,
                        max_retries=run.max_retries,
                        sandbox_image=run.sandbox_image or "",
                        setup_command=run.setup_command or "",
                    ),
                    thread_config(run.id),
                )
        except IssueSolverError as exc:
            self._record_failure(run_id, short_message(exc))
        except Exception as exc:
            logger.exception("Run %s crashed", run_id)
            # Only the type name: an exception's text can contain request details or secrets.
            self._record_failure(run_id, f"Unexpected error: {type(exc).__name__}")

    def resume(self, run_id: str, answer: dict[str, Any]) -> ResumeOutcome:
        """Hand a human's answer to the run paused at the approval gate.

        Runs on the caller's thread (the approve request waits for the pull request). Like
        ``execute`` it never raises: a failure marks the run failed and returns
        ``"finished"``. If the graph is not actually waiting at the gate, nothing is sent.
        """
        try:
            with self._session_factory() as session:
                repository = RunRepository(session)
                owner = repository.get_run(run_id).user_id
                graph = build_graph(self._deps_factory(repository, owner), self._checkpointer)
                config = thread_config(run_id)
                if tuple(graph.get_state(config).next) != (_APPROVAL_NODE,):
                    return "not_paused"
                graph.invoke(Command(resume=answer), config)
                waiting = tuple(graph.get_state(config).next) == (_APPROVAL_NODE,)
                return "paused_again" if waiting else "finished"
        except IssueSolverError as exc:
            self._record_failure(run_id, short_message(exc))
        except Exception as exc:
            logger.exception("Resuming run %s crashed", run_id)
            self._record_failure(run_id, f"Unexpected error: {type(exc).__name__}")
        return "finished"

    def discard_workspace(self, run_id: str) -> None:
        """Delete the run's cloned repository. Raises if the files cannot be removed."""
        self._workspace_cleaner(run_id)

    def _record_failure(self, run_id: str, message: str) -> None:
        """Mark the run failed unless a node already did. Must never raise itself."""
        try:
            with self._session_factory() as session:
                repository = RunRepository(session)
                status = repository.get_run(run_id, refresh=True).status
                if status in {RunStatus.FAILED.value, RunStatus.CANCELLED.value}:
                    return  # a node recorded the precise reason, or the user cancelled
                repository.add_event(run_id, EXECUTOR_NODE, "failed", message)
                repository.update_run(run_id, status=RunStatus.FAILED, error_message=message)
        except Exception:
            logger.exception("Could not record the failure of run %s", run_id)
