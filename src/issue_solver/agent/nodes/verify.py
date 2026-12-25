"""Graph nodes 5-6 and the routing after them: run the tests, analyze failures, bound retries.

Flow (see ARCHITECTURE.md)::

    run_tests_in_sandbox --route_after_tests--> await_human_approval   (tests passed)
                                            \\-> analyze_test_failure   (failed, retries left)
                                            \\-> mark_failed            (retries used up / error)
    analyze_test_failure --> generate_and_apply_patch   (retry_count + 1)

Retry accounting: ``retry_count`` is the number of *retries already made*. The check happens
before it is incremented, so ``max_retries=3`` allows the first patch plus three retries, i.e.
up to four test runs. Repository code only ever runs inside the Docker sandbox, never here.
"""

import logging
from typing import Literal

from issue_solver.agent.nodes.common import (
    NodeDeps,
    StateUpdate,
    invoke_structured,
    is_cancelled,
    run_node,
    short_message,
)
from issue_solver.agent.prompts import FailureAnalysis, build_failure_analysis_messages
from issue_solver.agent.state import AgentState
from issue_solver.core.exceptions import LLMError, SandboxError
from issue_solver.db.models import RunStatus
from issue_solver.sandbox.parser import extract_failure_summary
from issue_solver.sandbox.runner import SandboxResult

logger = logging.getLogger(__name__)

NextNode = Literal["await_human_approval", "analyze_test_failure", "mark_failed"]

MAX_STORED_OUTPUT_CHARS = 12_000
MAX_FAILURE_NOTE_CHARS = 300
MAX_ERROR_MESSAGE_CHARS = 1_000
_FULL_OUTPUT_DIVIDER = "\n\n--- full output ---\n"


def _stored_output(result: SandboxResult) -> str:
    """Text kept as ``test_output`` (state, database, API).

    A failed run leads with the failure summary and any timeout or out-of-memory reason, then
    the full log. Prompts keep the *start* of long text, so the key facts must come first.
    """
    if result.passed:
        return result.output
    lead = result.summary.strip()
    text = f"{lead}{_FULL_OUTPUT_DIVIDER}{result.output}" if lead else result.output
    return text[:MAX_STORED_OUTPUT_CHARS]


def _result_summary(result: SandboxResult) -> str:
    seconds = f"{result.duration_seconds:.1f}s"
    if result.timed_out:
        return f"Tests timed out and were killed after {seconds}"
    if result.oom_killed:
        return f"Tests were killed for exceeding the memory limit after {seconds}"
    verdict = "passed" if result.passed else "failed"
    return f"Tests {verdict} (exit code {result.exit_code}) in {seconds}"


def run_tests_in_sandbox(state: AgentState, deps: NodeDeps) -> StateUpdate:
    """Node 5: run the repository's tests, with the patch applied, in the Docker sandbox."""
    run_id = state["run_id"]

    def work() -> tuple[StateUpdate, str]:
        if deps.sandbox is None:
            raise SandboxError("No sandbox runner is configured")
        if not state["workspace_path"]:
            raise SandboxError("There is no workspace to test; the repository was not cloned")

        workspace_path, command = state["workspace_path"], state["test_command"]
        if state["sandbox_image"]:
            result = deps.sandbox.run_tests(workspace_path, command, image=state["sandbox_image"])
        else:  # the default image: call exactly as before
            result = deps.sandbox.run_tests(workspace_path, command)
        output = _stored_output(result)
        # update_run redacts secrets from test_output before it is stored.
        deps.repository.update_run(run_id, test_passed=result.passed, test_output=output)
        update: StateUpdate = {"test_passed": result.passed, "test_output": output}
        return update, _result_summary(result)

    return run_node(deps, state, "run_tests_in_sandbox", work)


def _failure_digest(test_output: str) -> str:
    """The short failure summary of a stored ``test_output`` (empty if none can be found).

    A failed run is stored as ``<summary> + divider + <full log>``, so the summary is simply
    the text before the divider. Re-extracting from the whole text would list every failure
    twice. Output without a divider (older or hand-written) is summarized directly.
    """
    lead, divider, _ = test_output.partition(_FULL_OUTPUT_DIVIDER)
    if divider:
        return lead.strip()
    return extract_failure_summary(test_output)


def _fallback_analysis(test_output: str) -> str:
    """Used when the LLM cannot analyze the failure: hand the raw failures to the next patch."""
    summary = _failure_digest(test_output) or test_output.strip()
    return f"Automatic analysis was unavailable. Raw test failures:\n{summary}"


def analyze_test_failure(state: AgentState, deps: NodeDeps) -> StateUpdate:
    """Node 6: explain the failure and count the retry.

    The analysis is advisory. If the LLM is unavailable, the raw failure summary is passed on
    instead and the retry still counts, so one provider hiccup does not end a run that has
    retries left. The retry budget is what bounds the loop.
    """
    run_id = state["run_id"]

    def work() -> tuple[StateUpdate, str]:
        retry = state["retry_count"] + 1
        note = ""
        try:
            analysis = invoke_structured(
                deps.llm,
                FailureAnalysis,
                build_failure_analysis_messages(
                    issue_title=state["issue_title"],
                    root_cause=state["root_cause"],
                    implementation_plan=state["implementation_plan"],
                    diff_patch=state["diff_patch"],
                    test_output=state["test_output"],
                ),
            )
            text = f"{analysis.analysis}\n\nNext steps:\n{analysis.next_steps}"
        except LLMError as exc:
            text = _fallback_analysis(state["test_output"])
            note = f" (LLM analysis unavailable: {short_message(exc, MAX_FAILURE_NOTE_CHARS)})"
            logger.warning("Failure analysis fell back to raw output for run %s", run_id)

        deps.repository.update_run(run_id, retry_count=retry)
        update: StateUpdate = {"failure_analysis": text, "retry_count": retry}
        return update, f"Analyzed test failure; retry {retry} of {state['max_retries']}{note}"

    return run_node(deps, state, "analyze_test_failure", work)


def route_after_tests(state: AgentState) -> NextNode:
    """Conditional edge after ``run_tests_in_sandbox``.

    * an earlier step failed        -> ``mark_failed``
    * tests passed                  -> ``await_human_approval``
    * failed, ``retry_count`` < max -> ``analyze_test_failure`` (which loops back to patching)
    * failed, ``retry_count`` >= max-> ``mark_failed``
    """
    if state["error_message"]:
        return "mark_failed"
    if state["test_passed"]:
        return "await_human_approval"
    if state["retry_count"] < state["max_retries"]:
        return "analyze_test_failure"
    return "mark_failed"


def mark_failed(state: AgentState, deps: NodeDeps) -> StateUpdate:
    """Terminal node for a run that cannot succeed. Safe to reach after a node already failed."""
    run_id = state["run_id"]
    earlier_failure = state["error_message"]
    if earlier_failure:
        message = earlier_failure
    else:
        retries = state["retry_count"]
        message = (
            f"Tests still failing after {retries} retr{'y' if retries == 1 else 'ies'} "
            f"(maximum {state['max_retries']})"
        )
        detail = _failure_digest(state["test_output"])
        if detail:
            message = f"{message}: {detail}"
    message = short_message(message, MAX_ERROR_MESSAGE_CHARS)  # one line, no secrets, bounded

    deps.repository.update_run(run_id, status=RunStatus.FAILED, error_message=message)
    if not earlier_failure:  # otherwise run_node already logged the original failure
        deps.repository.add_event(run_id, "mark_failed", "failed", message)
    if is_cancelled(deps, run_id):
        _discard_workspace(deps, run_id)
    return {"error_message": message}


def _discard_workspace(deps: NodeDeps, run_id: str) -> None:
    """Delete a cancelled run's clone. The cancel request already tried, but a step that was
    still running may have created the folder afterwards, so the run's own end cleans up too.
    Best effort: a locked file must not turn a clean stop into an error.
    """
    try:
        deps.workspace.cleanup(run_id)
    except Exception:
        logger.warning("Could not delete the workspace of cancelled run %s", run_id, exc_info=True)
