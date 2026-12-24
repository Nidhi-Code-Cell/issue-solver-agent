"""Graph nodes 7-9: the human approval gate, pull request creation, and rejection.

This is the Human-in-the-Loop boundary. The graph can only reach ``create_pr`` through
``await_human_approval``, which pauses with LangGraph's ``interrupt()`` until a person answers.

Two LangGraph facts shape the code here (verified against the installed version):

* A node is re-run from its first line every time it resumes, so everything before
  ``interrupt()`` must be safe to repeat.
* Raising on a bad answer would permanently poison the pause (a corrected resume gets the old
  bad answer back). So a bad answer is *asked again* with ``interrupt()``, and after
  ``MAX_ANSWER_ATTEMPTS`` bad answers the run is rejected: it fails closed, never open.

This module never merges, approves or force-pushes anything. See SECURITY.md.
"""

import logging
import re
from typing import Any, Literal

from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError, field_validator

from issue_solver.agent.nodes.common import (
    CANCELLED_MESSAGE,
    NodeDeps,
    StateUpdate,
    is_cancelled,
    run_node,
    short_message,
)
from issue_solver.agent.state import AgentState
from issue_solver.core.exceptions import (
    GitHubClientError,
    InvalidStateTransitionError,
    PatchApplicationError,
)
from issue_solver.core.logging import SecretRedactor
from issue_solver.db.models import RunStatus
from issue_solver.github.client import build_branch_name, build_pr_body

logger = logging.getLogger(__name__)

AWAIT_NODE = "await_human_approval"
MAX_ANSWER_ATTEMPTS = 3
MAX_REVIEWER_CHARS = 128
MAX_COMMENT_CHARS = 2_000
MAX_TITLE_CHARS = 100
MAX_ROOT_CAUSE_NOTE_CHARS = 300
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")  # keeps tab and newline for comments
_ANSWER_FORMAT = '{"approved": true | false, "reviewer": "<name>", "comment": "<optional>"}'


class ApprovalDecision(BaseModel):
    """A human's answer. ``approved`` must be a real boolean: "yes" or 1 never counts."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    approved: StrictBool
    reviewer: str = "unknown"
    comment: str | None = None

    @field_validator("reviewer")
    @classmethod
    def _clean_reviewer(cls, value: str) -> str:
        cleaned = " ".join(_CONTROL.sub("", value).split())[:MAX_REVIEWER_CHARS]
        return cleaned or "unknown"

    @field_validator("comment")
    @classmethod
    def _clean_comment(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = SecretRedactor().redact(_CONTROL.sub("", value)).strip()[:MAX_COMMENT_CHARS]
        return cleaned or None


def _test_summary(test_output: str) -> str:
    """One line describing the test result, e.g. ``3 passed in 0.05s``.

    pytest pads its last line with ``=`` characters; those are removed for readability.
    """
    lines = [line.strip() for line in test_output.splitlines() if line.strip()]
    summary = short_message(lines[-1], 200).strip("= ") if lines else ""
    return summary or "Tests passed"


def _review_payload(state: AgentState) -> dict[str, Any]:
    """Everything a reviewer needs to decide. Plain JSON types only (it is checkpointed)."""
    return {
        "run_id": state["run_id"],
        "issue_title": state["issue_title"],
        "root_cause": state["root_cause"],
        "implementation_plan": state["implementation_plan"],
        "diff_patch": state["diff_patch"],
        "test_summary": _test_summary(state["test_output"]),
        "retry_count": state["retry_count"],
        "answer_format": _ANSWER_FORMAT,
    }


def _enter_waiting(deps: NodeDeps, run_id: str) -> None:
    """Mark the run as waiting for a person. Idempotent: the node re-runs on every resume.

    "Already paused" is read from the event log, not from the run's status: the API claims a
    run (status -> ``running``) *before* it resumes the graph, and that must not make this
    node think it is entering the wait for the first time.
    """
    already_paused = any(
        e.node_name == AWAIT_NODE and e.event_type == "interrupted"
        for e in deps.repository.list_events(run_id)
    )
    if not already_paused:
        deps.repository.update_run(run_id, status=RunStatus.AWAITING_APPROVAL)
        deps.repository.add_event(
            run_id, AWAIT_NODE, "interrupted", "Tests passed; waiting for human approval"
        )


def _ask_for_decision(payload: dict[str, Any]) -> ApprovalDecision:
    """Pause until a valid answer arrives. Bad answers are asked again, then rejected."""
    shown = payload
    for _ in range(MAX_ANSWER_ATTEMPTS):
        answer = interrupt(shown)
        try:
            return ApprovalDecision.model_validate(answer)
        except ValidationError as exc:
            problem = short_message(exc, 300)
            shown = {**payload, "error": f"Invalid answer, send {_ANSWER_FORMAT}. ({problem})"}
    return ApprovalDecision(
        approved=False,
        reviewer="system",
        comment=f"Rejected automatically after {MAX_ANSWER_ATTEMPTS} invalid answers",
    )


def _record_decision(deps: NodeDeps, run_id: str, decision: ApprovalDecision) -> None:
    """Persist the audit record once, and take the run out of ``awaiting_approval``."""
    already_recorded = bool(deps.repository.list_approvals(run_id))
    if not already_recorded:  # the node can re-run after a crash; never record twice
        deps.repository.record_approval(
            run_id, decision.approved, decision.reviewer, decision.comment
        )
        verdict = "approved" if decision.approved else "rejected"
        deps.repository.add_event(
            run_id, AWAIT_NODE, "resumed", f"Run {verdict} by {decision.reviewer}"
        )
    # No longer awaiting: a second approve request now gets 409 instead of a second resume.
    deps.repository.update_run(run_id, status=RunStatus.RUNNING)


def await_human_approval(state: AgentState, deps: NodeDeps) -> StateUpdate:
    """Node 7: pause for a human decision. Resume with ``Command(resume={"approved": ...})``."""
    run_id = state["run_id"]
    if is_cancelled(deps, run_id):  # cancelled just before the pause: do not wait
        deps.repository.add_event(
            run_id, AWAIT_NODE, "cancelled", "Not waiting for approval: the run was cancelled"
        )
        return {"error_message": CANCELLED_MESSAGE}
    _enter_waiting(deps, run_id)
    decision = _ask_for_decision(_review_payload(state))
    _record_decision(deps, run_id, decision)
    return {"human_approved": decision.approved, "human_comment": decision.comment}


def route_after_approval(
    state: AgentState,
) -> Literal["create_pr", "mark_rejected", "mark_failed"]:
    """Only an explicit ``True`` opens a PR. ``None``, ``False`` or anything else rejects.

    A run that failed or was cancelled before the decision goes to ``mark_failed`` instead.
    """
    if state["error_message"]:
        return "mark_failed"
    return "create_pr" if state["human_approved"] is True else "mark_rejected"


def _require_approved_and_verified(state: AgentState, deps: NodeDeps) -> None:
    """Refuse to touch GitHub unless a person approved and the tests passed."""
    if state["human_approved"] is not True:
        raise InvalidStateTransitionError("A pull request needs explicit human approval")
    approvals = deps.repository.list_approvals(state["run_id"])
    if not any(a.approved for a in approvals):
        raise InvalidStateTransitionError("No recorded human approval exists for this run")
    if not state["test_passed"]:
        raise InvalidStateTransitionError("A pull request needs passing tests")
    if not state["diff_patch"].strip():
        raise InvalidStateTransitionError("There is no patch to submit")


def _commit_message(state: AgentState) -> str:
    title = short_message(state["issue_title"], MAX_TITLE_CHARS)
    cause = short_message(state["root_cause"], MAX_ROOT_CAUSE_NOTE_CHARS)
    return (
        f"fix: resolve issue #{state['issue_number']}: {title}\n\n"
        f"Root cause: {cause}\n\n"
        "Generated by Issue Solver Agent and approved by a human reviewer."
    )


def create_pr(state: AgentState, deps: NodeDeps) -> StateUpdate:
    """Node 8: commit the approved patch to a feature branch, push it and open a pull request.

    Never merges. The branch name is fixed to ``fix/issue-<n>-<run id prefix>``, so ``main`` and
    ``master`` cannot be pushed to.
    """
    run_id = state["run_id"]

    def work() -> tuple[StateUpdate, str]:
        _require_approved_and_verified(state, deps)
        deps.workspace.attach(run_id)
        if deps.workspace.get_diff() != state["diff_patch"]:
            raise PatchApplicationError(
                "The workspace changed after the patch was approved; refusing to push it"
            )

        branch = build_branch_name(state["issue_number"], run_id)
        deps.workspace.create_branch_and_push(
            branch, _commit_message(state), token=deps.github_token
        )
        deps.repository.update_run(run_id, branch_name=branch)

        title = (
            f"Fix #{state['issue_number']}: {short_message(state['issue_title'], MAX_TITLE_CHARS)}"
        )
        body = build_pr_body(
            state["issue_number"],
            state["root_cause"],
            state["test_passed"],
            _test_summary(state["test_output"]),
        )
        try:
            pr_url = deps.github.open_pull_request(state["repo_url"], branch, title, body)
        except GitHubClientError as exc:
            raise GitHubClientError(
                f"Branch {branch} was pushed but the pull request could not be opened: {exc}"
            ) from exc

        deps.repository.update_run(run_id, pr_url=pr_url, status=RunStatus.COMPLETED)
        return {"branch_name": branch, "pr_url": pr_url}, f"Opened pull request {pr_url}"

    return run_node(deps, state, "create_pr", work)


def mark_rejected(state: AgentState, deps: NodeDeps) -> StateUpdate:
    """Node 9: terminal node for a rejected run. Nothing was pushed and no PR was opened."""
    run_id = state["run_id"]

    def work() -> tuple[StateUpdate, str]:
        deps.repository.update_run(run_id, status=RunStatus.REJECTED)
        return {}, "Run rejected by the reviewer; no branch was pushed and no PR was opened"

    return run_node(deps, state, "mark_rejected", work)
