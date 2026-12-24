"""Unit tests for the approval models, routing, create_pr guards and interrupt handling."""

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from langgraph.errors import GraphInterrupt
from pydantic import ValidationError

from issue_solver.agent.nodes import approval as approval_module
from issue_solver.agent.nodes import common
from issue_solver.agent.nodes.approval import (
    MAX_COMMENT_CHARS,
    MAX_REVIEWER_CHARS,
    ApprovalDecision,
    create_pr,
    mark_rejected,
    route_after_approval,
)
from issue_solver.agent.nodes.common import NodeDeps, run_node
from issue_solver.agent.nodes.verify import route_after_tests
from issue_solver.core.exceptions import GitHubClientError, PatchApplicationError
from issue_solver.db.repository import RunRepository
from node_support import (
    PLAN,
    RUN_ID,
    build_deps,
    events_of,
    fake_github,
    local_workspace,
    make_origin,
    make_state,
    scripted_llm,
)

DIFF = "diff --git a/pagination.py b/pagination.py\n--- a/pagination.py\n+++ b/pagination.py\n"


# --- ApprovalDecision -----------------------------------------------------------------------


@pytest.mark.parametrize("value", [True, False])
def test_real_booleans_are_accepted(value: bool) -> None:
    assert ApprovalDecision.model_validate({"approved": value}).approved is value


@pytest.mark.parametrize(
    "answer",
    [
        {"approved": "true"},
        {"approved": "yes"},
        {"approved": "false"},
        {"approved": 1},
        {"approved": 0},
        {"approved": None},
        {"approved": []},
        {},
        {"reviewer": "alice"},
        "approve",
        None,
        [True],
        True,
    ],
)
def test_anything_that_is_not_a_real_boolean_answer_is_rejected(answer: Any) -> None:
    with pytest.raises(ValidationError):
        ApprovalDecision.model_validate(answer)


def test_defaults_and_unknown_keys() -> None:
    decision = ApprovalDecision.model_validate({"approved": True, "role": "admin", "x": 1})

    assert decision.reviewer == "unknown"
    assert decision.comment is None


def test_reviewer_is_cleaned_and_bounded() -> None:
    assert (
        ApprovalDecision(approved=True, reviewer="  al\x00ice\n\tSmith ").reviewer == "alice Smith"
    )
    assert ApprovalDecision(approved=True, reviewer="   ").reviewer == "unknown"
    assert ApprovalDecision(approved=True, reviewer="\x00\x01").reviewer == "unknown"
    assert len(ApprovalDecision(approved=True, reviewer="r" * 500).reviewer) == MAX_REVIEWER_CHARS


def test_an_explicit_null_comment_is_accepted() -> None:
    # A JSON client can send "comment": null; that must behave like no comment.
    decision = ApprovalDecision.model_validate({"approved": True, "comment": None})

    assert decision.comment is None


def test_comment_is_cleaned_redacted_and_bounded() -> None:
    comment = "ok\x00 here is ghp_abcdEFGH1234567890\nsecond line\tkept"

    decision = ApprovalDecision(approved=False, comment=comment)

    assert decision.comment is not None
    assert "ghp_abcdEFGH1234567890" not in decision.comment
    assert "\x00" not in decision.comment
    assert "second line\tkept" in decision.comment  # newlines and tabs survive
    assert ApprovalDecision(approved=True, comment="   ").comment is None
    assert (
        len(ApprovalDecision(approved=True, comment="c" * 5000).comment or "") == MAX_COMMENT_CHARS
    )


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("=" * 30 + " 2 passed in 0.09s " + "=" * 30, "2 passed in 0.09s"),
        ("noise\n3 passed in 0.05s\n", "3 passed in 0.05s"),
        ("== 1 passed, 1 skipped in 0.1s ==\n\n", "1 passed, 1 skipped in 0.1s"),
        ("", "Tests passed"),
        ("\n  \n", "Tests passed"),
        ("=====", "Tests passed"),
        ("x" * 500, "x" * 200),
    ],
)
def test_the_test_summary_is_one_clean_line(output: str, expected: str) -> None:
    assert approval_module._test_summary(output) == expected


# --- routing --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("approved", "expected"),
    [
        (True, "create_pr"),
        (False, "mark_rejected"),
        (None, "mark_rejected"),  # no decision yet is never an approval
        ("yes", "mark_rejected"),
        (1, "mark_rejected"),
    ],
)
def test_only_an_explicit_true_opens_a_pull_request(approved: Any, expected: str) -> None:
    assert route_after_approval(make_state(human_approved=approved)) == expected


def test_the_only_way_to_the_gate_is_through_passing_tests() -> None:
    # create_pr is reachable only via await_human_approval, which only passing tests lead to.
    passing = make_state(test_passed=True, retry_count=0)
    failing = make_state(test_passed=False, retry_count=0)

    assert route_after_tests(passing) == "await_human_approval"
    assert route_after_tests(failing) != "await_human_approval"
    assert route_after_tests({**passing, "error_message": "x"}) == "mark_failed"  # type: ignore[typeddict-item]


# --- create_pr refuses unless everything is in order ----------------------------------------


def _deps(tmp_path: Path, repository: RunRepository, **kwargs: Any) -> NodeDeps:
    workspace, _ = local_workspace(tmp_path / "ws", make_origin(tmp_path / "o"))
    return build_deps(repository, workspace, llm=scripted_llm(), github=fake_github(), **kwargs)


def _ready_state(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "human_approved": True,
        "test_passed": True,
        "diff_patch": DIFF,
        "root_cause": PLAN["root_cause"],
        "test_output": "3 passed in 0.05s",
    }
    values.update(overrides)
    return make_state(**values)


def _record_approval(repository: RunRepository, approved: bool = True) -> None:
    repository.record_approval(RUN_ID, approved, "alice")


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"human_approved": None}, "explicit human approval"),
        ({"human_approved": False}, "explicit human approval"),
        ({"human_approved": "yes"}, "explicit human approval"),
        ({"test_passed": False}, "passing tests"),
        ({"diff_patch": ""}, "no patch to submit"),
        ({"diff_patch": "   \n"}, "no patch to submit"),
    ],
)
def test_create_pr_refuses_without_approval_passing_tests_or_a_patch(
    tmp_path: Path, repository: RunRepository, overrides: dict[str, Any], message: str
) -> None:
    deps = _deps(tmp_path, repository)
    _record_approval(repository)

    update = create_pr(_ready_state(**overrides), deps)

    assert message in update["error_message"]
    assert deps.github.open_pull_request.call_count == 0  # type: ignore[attr-defined]
    assert repository.get_run(RUN_ID).status == "failed"
    assert repository.get_run(RUN_ID).branch_name is None


def test_create_pr_refuses_when_no_approval_was_recorded_in_the_database(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps = _deps(tmp_path, repository)

    update = create_pr(_ready_state(), deps)  # the state says approved, but the audit log is empty

    assert "No recorded human approval" in update["error_message"]
    assert deps.github.open_pull_request.call_count == 0  # type: ignore[attr-defined]


def test_a_recorded_rejection_is_not_an_approval(tmp_path: Path, repository: RunRepository) -> None:
    deps = _deps(tmp_path, repository)
    _record_approval(repository, approved=False)

    update = create_pr(_ready_state(), deps)

    assert "No recorded human approval" in update["error_message"]


# --- mark_rejected --------------------------------------------------------------------------


def test_mark_rejected_sets_the_status_and_touches_nothing_else(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps = _deps(tmp_path, repository)

    update = mark_rejected(make_state(human_approved=False), deps)

    assert update == {}
    run = repository.get_run(RUN_ID)
    assert run.status == "rejected"
    assert run.branch_name is None and run.pr_url is None
    assert events_of(repository, "mark_rejected")[-1][2] == (
        "Run rejected by the reviewer; no branch was pushed and no PR was opened"
    )
    assert deps.github.method_calls == []  # type: ignore[attr-defined]


# --- a pause is control flow, not a crash ---------------------------------------------------


def test_run_node_lets_an_interrupt_pass_without_marking_the_run_failed(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps = _deps(tmp_path, repository)

    def pauses() -> tuple[dict[str, Any], str]:
        raise GraphInterrupt()

    with pytest.raises(GraphInterrupt):
        run_node(deps, make_state(), "await_human_approval", pauses)

    assert repository.get_run(RUN_ID).status != "failed"
    assert [e[1] for e in events_of(repository)] == ["started"]  # no "failed" or "crashed"


def test_run_node_still_records_and_raises_real_bugs(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps = _deps(tmp_path, repository)

    def crashes() -> tuple[dict[str, Any], str]:
        raise ZeroDivisionError("bug")

    with pytest.raises(ZeroDivisionError):
        run_node(deps, make_state(), "some_node", crashes)

    assert repository.get_run(RUN_ID).status == "failed"
    assert issubclass(GraphInterrupt, common.GraphBubbleUp)  # why the pause passes through


# --- errors in a cancelled run are not failures ----------------------------------------------


def _cancelled_run(repository: RunRepository) -> None:
    repository.transition_status(RUN_ID, ["queued"], "cancelled")


@pytest.mark.parametrize(
    "error",
    [
        PatchApplicationError("workspace is gone"),
        GitHubClientError("git clone failed"),
        FileNotFoundError("[Errno 2] No such file or directory"),
        ZeroDivisionError("anything at all"),
    ],
)
def test_an_error_in_a_cancelled_run_is_a_stop_not_a_failure(
    tmp_path: Path, repository: RunRepository, error: Exception
) -> None:
    deps = _deps(tmp_path, repository)
    _cancelled_run(repository)
    # The cancel arrives while the step is running, after run_node's own pre-check.
    deps.repository.transition_status(RUN_ID, ["cancelled"], "cancelled")

    def fails() -> tuple[dict[str, Any], str]:
        raise error

    # Bypass the pre-check: this is a step that had already started when the cancel landed.
    with patch.object(common, "is_cancelled", side_effect=[False, True]):
        update = run_node(deps, make_state(), "explore_repo", fails)

    assert update == {"error_message": "Run was cancelled"}
    events = events_of(repository)
    assert ("explore_repo", "cancelled", "explore_repo stopped: the run was cancelled") in events
    assert not [e for e in events if e[1] == "failed"]
    run = repository.get_run(RUN_ID, refresh=True)
    assert run.status == "cancelled" and run.error_message is None  # no artifact error stored


def test_the_same_errors_in_a_live_run_are_still_failures(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps = _deps(tmp_path, repository)

    def fails() -> tuple[dict[str, Any], str]:
        raise PatchApplicationError("workspace is gone")

    update = run_node(deps, make_state(), "explore_repo", fails)

    assert update["error_message"] == "explore_repo failed: workspace is gone"
    assert repository.get_run(RUN_ID, refresh=True).status == "failed"


def test_a_bug_in_a_live_run_still_raises(tmp_path: Path, repository: RunRepository) -> None:
    deps = _deps(tmp_path, repository)

    def crashes() -> tuple[dict[str, Any], str]:
        raise ZeroDivisionError("bug")

    with pytest.raises(ZeroDivisionError):
        run_node(deps, make_state(), "some_node", crashes)


def test_a_database_error_while_checking_for_cancel_does_not_hide_the_real_error(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps = _deps(tmp_path, repository)

    def fails() -> tuple[dict[str, Any], str]:
        raise PatchApplicationError("the real problem")

    with patch.object(common, "is_cancelled", side_effect=[False, RuntimeError("db down")]):
        update = run_node(deps, make_state(), "explore_repo", fails)

    assert update["error_message"] == "explore_repo failed: the real problem"


# --- the hard safety rule: no merge, no force-push, no push to main -------------------------


@pytest.mark.parametrize("module", [approval_module])
def test_the_approval_module_contains_no_merge_or_force_push_code(module: Any) -> None:
    code = "\n".join(
        line
        for line in Path(module.__file__).read_text(encoding="utf-8").splitlines()
        if not line.strip().startswith(("#", '"', "'"))
    )

    for forbidden in (".merge(", "merge_pull", "--force", "force=True", "push_to_main"):
        assert forbidden not in code, forbidden


def test_the_graph_module_has_no_merge_capability() -> None:
    from issue_solver.agent import graph as graph_module

    source = Path(graph_module.__file__).read_text(encoding="utf-8")

    assert "merge_pull" not in source and ".merge(" not in source
    assert "interrupt_before" not in source  # the gate is the node's own interrupt()
