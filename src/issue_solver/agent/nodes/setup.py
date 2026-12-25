"""Node: install the repository's dependencies in the sandbox, once per run.

Only runs when the run has a ``setup_command`` (see ``graph._route_after_diagnosis``). It runs
once, before the first patch: a retry replaces the patch but the installed dependencies stay,
because they are hidden from git (``WorkspaceManager.hide_install_artifacts``) and so survive
``reset_changes``.
"""

import logging

from issue_solver.agent.nodes.common import NodeDeps, StateUpdate, run_node
from issue_solver.agent.state import AgentState
from issue_solver.core.exceptions import SandboxError
from issue_solver.sandbox.runner import SandboxResult

logger = logging.getLogger(__name__)

_MAX_STORED_OUTPUT_CHARS = 12_000


def _last_line(text: str) -> str:
    """The last non-empty line of the output: usually the package manager's actual error."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def _failure_reason(result: SandboxResult) -> str:
    if result.timed_out or result.oom_killed:
        return result.summary.strip()
    reason = f"dependency install failed (exit code {result.exit_code})"
    detail = _last_line(result.output)
    return f"{reason}: {detail}" if detail else reason


def setup_sandbox(state: AgentState, deps: NodeDeps) -> StateUpdate:
    """Node 3b: install dependencies with the run's ``setup_command``, then hide the result."""
    run_id = state["run_id"]

    def work() -> tuple[StateUpdate, str]:
        if deps.sandbox is None:
            raise SandboxError("No sandbox runner is configured")
        if not state["workspace_path"]:
            raise SandboxError("There is no workspace to set up; the repository was not cloned")

        result = deps.sandbox.run_setup(
            state["workspace_path"],
            state["setup_command"],
            image=state["sandbox_image"] or None,
        )
        if not result.passed:
            # Keep the install log where people already look for test output.
            deps.repository.update_run(
                run_id, test_output=result.output[-_MAX_STORED_OUTPUT_CHARS:]
            )
            raise SandboxError(_failure_reason(result))

        deps.workspace.attach(run_id)
        hidden = deps.workspace.hide_install_artifacts()
        summary = (
            f"Dependencies installed in {result.duration_seconds:.1f}s; "
            f"{len(hidden)} new path(s) kept out of the diff"
        )
        return {}, summary

    return run_node(deps, state, "setup_sandbox", work)
