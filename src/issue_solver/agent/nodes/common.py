"""Plumbing shared by the graph nodes: dependencies, run bookkeeping and safe LLM calls.

A node is a plain function ``node(state, deps) -> partial state update``. The graph builder
(TASK-014) binds ``deps`` with ``functools.partial``, so nodes can be tested with fakes and
never create a GitHub client, LLM or workspace themselves.
"""

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from langchain_core.exceptions import OutputParserException
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langgraph.errors import GraphBubbleUp
from pydantic import BaseModel, ValidationError

from issue_solver.agent.state import AgentState
from issue_solver.core.exceptions import IssueSolverError, LLMError, LLMOutputError
from issue_solver.core.logging import SecretRedactor
from issue_solver.db.models import RunStatus
from issue_solver.db.repository import RunRepository
from issue_solver.github.client import GitHubClient
from issue_solver.github.workspace import WorkspaceManager
from issue_solver.sandbox.runner import DockerSandboxRunner

logger = logging.getLogger(__name__)

StateUpdate = dict[str, Any]

# Waits (seconds) before each retry of a transient provider error such as HTTP 503 or 429.
LLM_RETRY_DELAYS: tuple[float, ...] = (5.0, 15.0)
_TRANSIENT_ERROR = re.compile(
    r"\b(429|500|502|503|504)\b|UNAVAILABLE|RESOURCE_EXHAUSTED|overloaded|rate.?limit|timed? ?out",
    re.IGNORECASE,
)
_MAX_MESSAGE_CHARS = 400
CANCELLED_MESSAGE = "Run was cancelled"


@dataclass(frozen=True)
class NodeDeps:
    """Everything a node needs from the outside world."""

    repository: RunRepository
    github: GitHubClient
    workspace: WorkspaceManager
    llm: BaseChatModel
    # Only needed to clone private repositories; kept out of reprs and logs.
    github_token: str | None = field(default=None, repr=False)
    # Only the verification nodes run tests; the earlier nodes never touch it.
    sandbox: DockerSandboxRunner | None = None


def short_message(value: object, limit: int = _MAX_MESSAGE_CHARS) -> str:
    """One-line, secret-free, length-bounded text for events, errors and logs."""
    text = " ".join(str(value).split())
    return SecretRedactor().redact(text)[:limit] or type(value).__name__


def is_cancelled(deps: NodeDeps, run_id: str) -> bool:
    """True if the run was cancelled. Reads the database fresh: the cancel comes from
    another thread (the API), so this thread's cached copy of the run may be stale."""
    return deps.repository.get_run(run_id, refresh=True).status == RunStatus.CANCELLED.value


def run_node(
    deps: NodeDeps,
    state: AgentState,
    node_name: str,
    work: Callable[[], tuple[StateUpdate, str]],
) -> StateUpdate:
    """Run ``work`` between ``started`` and ``completed``/``failed`` run events.

    ``work`` returns ``(state_update, summary)``. Expected failures (any ``IssueSolverError``)
    are recorded, mark the run ``failed`` and come back as ``{"error_message": ...}`` so the
    graph can route to its failure end. Anything else is a bug: it is recorded and re-raised.

    A cancelled run does no further work: the step is skipped and the graph is routed to its
    end. This is cooperative (a step already running finishes), but it is checked before every
    step, so a cancelled run never reaches ``create_pr``'s push.
    """
    run_id = state["run_id"]
    if is_cancelled(deps, run_id):
        deps.repository.add_event(
            run_id, node_name, "cancelled", f"{node_name} skipped: the run was cancelled"
        )
        return {"error_message": CANCELLED_MESSAGE}
    deps.repository.add_event(run_id, node_name, "started", f"{node_name} started")
    try:
        update, summary = work()
    except GraphBubbleUp:
        raise  # a pause (interrupt) is control flow, not a failure
    except IssueSolverError as exc:
        if _stopped_by_cancel(deps, run_id, node_name):
            return {"error_message": CANCELLED_MESSAGE}
        message = f"{node_name} failed: {short_message(exc)}"
        _record_failure(deps, run_id, node_name, message)
        return {"error_message": message}
    except Exception as exc:
        if _stopped_by_cancel(deps, run_id, node_name):
            return {"error_message": CANCELLED_MESSAGE}
        _record_failure(deps, run_id, node_name, f"{node_name} crashed: {type(exc).__name__}")
        raise
    deps.repository.add_event(run_id, node_name, "completed", summary)
    return update


def _stopped_by_cancel(deps: NodeDeps, run_id: str, node_name: str) -> bool:
    """True if a step's error happened in a cancelled run, and record that it stopped.

    Cancelling deletes the run's workspace while a step may still be using it, so errors
    right after a cancel are a consequence of it, not a failure worth reporting.
    """
    try:
        if not is_cancelled(deps, run_id):
            return False
        deps.repository.add_event(
            run_id, node_name, "cancelled", f"{node_name} stopped: the run was cancelled"
        )
        return True
    except Exception:
        logger.exception("Could not check whether run %s was cancelled", run_id)
        return False


def _record_failure(deps: NodeDeps, run_id: str, node_name: str, message: str) -> None:
    """Persist a failure. A bookkeeping error must never hide the failure that caused it."""
    try:
        deps.repository.add_event(run_id, node_name, "failed", message)
        deps.repository.update_run(run_id, status=RunStatus.FAILED, error_message=message)
    except Exception:
        logger.exception("Could not record failure of %s for run %s", node_name, run_id)


def invoke_structured[T: BaseModel](
    llm: BaseChatModel, schema: type[T], messages: list[BaseMessage]
) -> T:
    """Ask the model for an answer in the shape of ``schema``.

    Transient provider errors (503, 429, timeouts) are retried after short waits. A malformed
    answer raises ``LLMOutputError`` (the caller may re-ask); anything else raises ``LLMError``.
    """
    try:
        runnable = llm.with_structured_output(schema)
    except NotImplementedError as exc:
        raise LLMError("The configured model does not support structured output") from exc

    delays = iter(LLM_RETRY_DELAYS)
    while True:
        try:
            result = runnable.invoke(messages)
        except (ValidationError, OutputParserException) as exc:
            raise LLMOutputError(
                f"Model output did not match {schema.__name__}: {short_message(exc)}"
            ) from exc
        except Exception as exc:
            delay = next(delays, None)
            if delay is None or not _TRANSIENT_ERROR.search(str(exc)):
                raise LLMError(
                    f"LLM request failed ({type(exc).__name__}): {short_message(exc)}"
                ) from exc
            logger.warning("Transient LLM error, retrying in %.0fs: %s", delay, short_message(exc))
            time.sleep(delay)
            continue
        break

    if not isinstance(result, schema):
        raise LLMOutputError(f"Model returned no usable {schema.__name__}")
    return result
