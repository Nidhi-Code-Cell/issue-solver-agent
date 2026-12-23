"""The approval gate node in isolation: what it writes, and what a re-run of it must not repeat.

``interrupt()`` is patched to return a decision straight away, so the node can be called more than
once (as LangGraph does on every resume and after a crash) and the database inspected each time.
"""

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from issue_solver.agent.nodes import approval as approval_module
from issue_solver.agent.nodes.approval import MAX_ANSWER_ATTEMPTS, await_human_approval
from issue_solver.agent.nodes.common import NodeDeps
from issue_solver.db.repository import RunRepository
from node_support import (
    RUN_ID,
    build_deps,
    events_of,
    fake_github,
    local_workspace,
    make_origin,
    make_state,
    scripted_llm,
)

APPROVE = {"approved": True, "reviewer": "alice", "comment": "ok"}
REJECT = {"approved": False, "reviewer": "bob", "comment": "no"}


def _deps(tmp_path: Path, repository: RunRepository) -> NodeDeps:
    workspace, _ = local_workspace(tmp_path / "ws", make_origin(tmp_path / "o"))
    return build_deps(repository, workspace, llm=scripted_llm(), github=fake_github())


def _gate(deps: NodeDeps, answer: Any) -> dict[str, Any]:
    with patch.object(approval_module, "interrupt", return_value=answer):
        return await_human_approval(make_state(test_output="3 passed in 0.1s"), deps)


def test_the_run_is_awaiting_approval_while_the_node_waits_and_running_after_the_decision(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps = _deps(tmp_path, repository)
    seen: dict[str, str] = {}

    def waiting(_payload: Any) -> dict[str, Any]:
        seen["status_while_paused"] = repository.get_run(RUN_ID).status
        return APPROVE

    with patch.object(approval_module, "interrupt", side_effect=waiting):
        await_human_approval(make_state(test_output="3 passed in 0.1s"), deps)

    assert seen["status_while_paused"] == "awaiting_approval"
    # Once a person has decided, the run is no longer "awaiting": a second approve request must
    # get 409 Conflict instead of resuming the graph a second time while the PR is being made.
    assert repository.get_run(RUN_ID).status == "running"


def test_a_rejection_also_leaves_the_awaiting_state(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps = _deps(tmp_path, repository)

    update = _gate(deps, REJECT)

    assert update == {"human_approved": False, "human_comment": "no"}
    assert repository.get_run(RUN_ID).status == "running"
    (approval,) = repository.list_approvals(RUN_ID)
    assert (approval.approved, approval.reviewer) == (False, "bob")


def test_the_decision_is_recorded_once_even_if_the_node_runs_again(
    tmp_path: Path, repository: RunRepository
) -> None:
    # LangGraph re-runs the node after a crash that happened after the decision was recorded.
    deps = _deps(tmp_path, repository)

    first = _gate(deps, APPROVE)
    second = _gate(deps, APPROVE)

    assert first == second == {"human_approved": True, "human_comment": "ok"}
    assert len(repository.list_approvals(RUN_ID)) == 1
    resumed = [e for e in events_of(repository, "await_human_approval") if e[1] == "resumed"]
    assert resumed == [("await_human_approval", "resumed", "Run approved by alice")]
    assert repository.get_run(RUN_ID).status == "running"


def test_a_re_run_cannot_change_the_recorded_decision(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps = _deps(tmp_path, repository)
    _gate(deps, APPROVE)

    _gate(deps, REJECT)  # a later, conflicting answer must not rewrite the audit record

    (approval,) = repository.list_approvals(RUN_ID)
    assert (approval.approved, approval.reviewer) == (True, "alice")


def test_the_first_visit_logs_the_pause_and_sets_the_awaiting_status(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps = _deps(tmp_path, repository)

    with patch.object(approval_module, "interrupt", side_effect=lambda _p: APPROVE):
        await_human_approval(make_state(test_output="3 passed in 0.1s"), deps)

    interrupted = [
        e for e in events_of(repository, "await_human_approval") if e[1] == "interrupted"
    ]
    assert interrupted == [
        ("await_human_approval", "interrupted", "Tests passed; waiting for human approval")
    ]


def test_the_review_payload_carries_the_decision_inputs_and_only_json_types(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps = _deps(tmp_path, repository)
    payloads: list[dict[str, Any]] = []

    def capture(payload: dict[str, Any]) -> dict[str, Any]:
        payloads.append(payload)
        return APPROVE

    state = make_state(
        issue_title="Fix pagination",
        root_cause="off by one",
        implementation_plan="1. fix it",
        diff_patch="diff --git a/x b/x\n",
        test_output="noise\n3 passed in 0.1s\n",
        retry_count=2,
    )
    with patch.object(approval_module, "interrupt", side_effect=capture):
        await_human_approval(state, deps)

    (payload,) = payloads
    assert payload["test_summary"] == "3 passed in 0.1s"
    assert payload["retry_count"] == 2 and payload["diff_patch"] == "diff --git a/x b/x\n"
    assert all(isinstance(v, (str, int)) for v in payload.values())  # safe to checkpoint


def test_invalid_answers_are_asked_again_with_the_reason_and_then_fail_closed(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps = _deps(tmp_path, repository)
    shown: list[dict[str, Any]] = []

    def always_wrong(payload: dict[str, Any]) -> Any:
        shown.append(payload)
        return {"approved": "yes"}

    with patch.object(approval_module, "interrupt", side_effect=always_wrong):
        update = await_human_approval(make_state(test_output="ok"), deps)

    assert len(shown) == MAX_ANSWER_ATTEMPTS
    assert "error" not in shown[0] and all("Invalid answer" in p["error"] for p in shown[1:])
    assert update["human_approved"] is False  # never open
    (approval,) = repository.list_approvals(RUN_ID)
    assert (approval.approved, approval.reviewer) == (False, "system")


@pytest.mark.parametrize("answer", [{"approved": True}, {"approved": False}])
def test_the_answer_is_validated_before_anything_is_written(
    tmp_path: Path, repository: RunRepository, answer: dict[str, bool]
) -> None:
    deps = _deps(tmp_path, repository)

    with patch.object(approval_module, "interrupt", side_effect=[{"approved": "maybe"}, answer]):
        update = await_human_approval(make_state(test_output="ok"), deps)

    assert update["human_approved"] is answer["approved"]
    assert len(repository.list_approvals(RUN_ID)) == 1
