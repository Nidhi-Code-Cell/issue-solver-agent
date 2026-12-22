"""Graph node 4: ask the LLM for exact text edits, turn them into a diff and apply it.

The model never writes diff syntax. It returns ``search``/``replace`` edits, our code builds the
diff (``edits_to_unified_diff``) and ``WorkspaceManager.apply_unified_diff`` applies it with its
usual path-traversal and ``.git`` protections. Nothing in this module executes repository code.
"""

import logging
import re

from issue_solver.agent.edits import edits_to_unified_diff
from issue_solver.agent.nodes.common import (
    NodeDeps,
    StateUpdate,
    invoke_structured,
    run_node,
    short_message,
)
from issue_solver.agent.prompts import MAX_FILES, PatchProposal, build_patch_messages
from issue_solver.agent.state import AgentState
from issue_solver.core.exceptions import LLMOutputError, PatchApplicationError
from issue_solver.github.workspace import WorkspaceManager

logger = logging.getLogger(__name__)

NODE_NAME = "generate_and_apply_patch"
MAX_PATCH_ATTEMPTS = 3
MAX_EDITABLE_BYTES = 100_000


def _load_editable_files(workspace: WorkspaceManager, paths: list[str]) -> dict[str, str]:
    """Read candidate files the model may edit: they exist, are small and are valid UTF-8 text.

    Files that are missing, unsafe, too large or binary are skipped. Reading a truncated or
    lossy copy would let an edit produce a diff that damages the real file.
    """
    contents: dict[str, str] = {}
    for path in paths:
        if len(contents) >= MAX_FILES:
            break
        try:
            # One byte over the limit tells us the file is too big without reading it all.
            text = workspace.read_file_safe(path, max_bytes=MAX_EDITABLE_BYTES + 1)
        except PatchApplicationError:
            continue  # missing, a directory, or a path the workspace refuses
        too_big = len(text.encode("utf-8")) > MAX_EDITABLE_BYTES
        if too_big or "\x00" in text or "\ufffd" in text:
            continue
        contents[path] = text
    return contents


def _feedback(test_failure_notes: str, rejection: str) -> str:
    """Combine notes from the last failed test run with why the last edits were rejected."""
    parts = [test_failure_notes.strip()]
    if rejection:
        parts.append(f"Your previous edits could not be applied: {rejection}\nFix the edits.")
    return "\n\n".join(p for p in parts if p)


def generate_and_apply_patch(state: AgentState, deps: NodeDeps) -> StateUpdate:
    """Node 4: produce and apply a patch. Safe to run again after failed tests or a crash."""
    run_id = state["run_id"]

    def work() -> tuple[StateUpdate, str]:
        workspace = deps.workspace
        workspace.attach(run_id)
        # Always start from the pristine checkout: a retry replaces the old patch, it does not
        # stack on top of it, and a re-run after a crash never sees a half-applied patch.
        workspace.reset_changes()

        contents = _load_editable_files(workspace, state["candidate_files"])
        if not contents:
            raise PatchApplicationError(
                "None of the candidate files can be edited (missing, over 100 KB or not text)"
            )

        rejection = ""
        for attempt in range(1, MAX_PATCH_ATTEMPTS + 1):
            if attempt > 1:
                deps.repository.add_event(
                    run_id,
                    NODE_NAME,
                    "started",
                    f"Retrying patch (attempt {attempt}/{MAX_PATCH_ATTEMPTS}): {rejection}",
                )
            try:
                proposal = invoke_structured(
                    deps.llm,
                    PatchProposal,
                    build_patch_messages(
                        issue_title=state["issue_title"],
                        root_cause=state["root_cause"],
                        implementation_plan=state["implementation_plan"],
                        file_contents=contents,
                        failure_analysis=_feedback(state["failure_analysis"], rejection),
                        previous_diff=state["diff_patch"],
                    ),
                )
                workspace.apply_unified_diff(edits_to_unified_diff(proposal.edits, contents))
            except (LLMOutputError, PatchApplicationError) as exc:
                workspace.reset_changes()  # leave nothing half-applied between attempts
                rejection = short_message(exc)
                continue

            diff = workspace.get_diff()
            deps.repository.update_run(run_id, diff_patch=diff)
            changed = len(re.findall(r"^diff --git ", diff, re.MULTILINE))
            return {"diff_patch": diff}, f"Patch applied to {changed} file(s) (attempt {attempt})"

        raise PatchApplicationError(
            f"No applicable patch after {MAX_PATCH_ATTEMPTS} attempts: {rejection}"
        )

    return run_node(deps, state, NODE_NAME, work)
