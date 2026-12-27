"""Approve and cancel over HTTP: submit -> pause -> approve -> PR, plus every way it can go wrong.

Real: the app, the graph, the databases, git and a bare remote that accepts pushes. Faked: the LLM,
the GitHub API, the Docker sandbox. ``TestClient`` waits for the background task, so after a submit
the run is already waiting for approval; an approve request is synchronous and returns the outcome.
"""

import concurrent.futures
import re
import threading
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from api_support import APPROVE, ISO_Z, PR_URL, REJECT, Api
from issue_solver.core.exceptions import GitHubClientError, PatchApplicationError
from issue_solver.db.models import RunStatus
from issue_solver.github.workspace import WorkspaceManager
from node_support import (
    PLAN,
    fake_github,
    remote_branches,
    remote_file,
    sandbox_result,
    scripted_llm,
)

APPROVAL_KEYS = ["run_id", "status", "branch_name", "pr_url", "error_message"]


def paused_run(api: Api, **overrides: Any) -> str:
    """Submit a run and return its id once it is waiting at the approval gate."""
    run_id: str = api.submit(**overrides)["run_id"]
    assert api.detail(run_id)["status"] == "awaiting_approval"
    return run_id


def branch_for(run_id: str, number: int = 42) -> str:
    return f"fix/issue-{number}-{run_id[:8]}"


# --- approve: the happy path ----------------------------------------------------------------


def test_approving_a_paused_run_opens_the_pr_and_returns_its_url(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)

    response = api.approve(run_id)

    assert response.status_code == 200
    body = response.json()
    assert list(body) == APPROVAL_KEYS
    assert body == {
        "run_id": run_id,
        "status": "completed",
        "branch_name": branch_for(run_id),
        "pr_url": PR_URL,
        "error_message": None,
    }


def test_the_branch_reaches_the_remote_and_main_is_untouched(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)

    api.approve(run_id)

    assert remote_branches(api.remote) == sorted(["main", branch_for(run_id)])
    assert "end = start + page_size\n" in remote_file(
        api.remote, branch_for(run_id), "pagination.py"
    )
    assert "page_size - 1" in remote_file(api.remote, "main", "pagination.py")


def test_nothing_is_pushed_or_opened_until_somebody_approves(make_api: Any) -> None:
    api = make_api()

    paused_run(api)

    assert remote_branches(api.remote) == ["main"]
    assert api.github.open_pull_request.call_count == 0


def test_the_pull_request_is_opened_once_with_the_right_content(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)

    api.approve(run_id)

    api.github.open_pull_request.assert_called_once()
    repo_url, branch, title, body = api.github.open_pull_request.call_args.args
    assert branch == branch_for(run_id)
    assert title == "Fix #42: paginate() drops the last item"
    assert body.startswith("Closes #42") and "Status: **Passed**" in body
    # The only things the agent ever asks of GitHub: read the issue, open a pull request.
    assert {c[0] for c in api.github.method_calls} == {"fetch_issue", "open_pull_request"}


def test_the_run_record_and_event_log_show_the_decision(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)

    api.approve(run_id, reviewer="alice")
    detail = api.detail(run_id)

    assert detail["status"] == "completed"
    assert detail["branch_name"] == branch_for(run_id) and detail["pr_url"] == PR_URL
    assert detail["error_message"] is None
    pairs = [(e["node_name"], e["event_type"]) for e in api.events(run_id)]
    assert ("await_human_approval", "interrupted") in pairs
    assert ("await_human_approval", "resumed") in pairs
    assert pairs[-1] == ("create_pr", "completed")
    assert pairs.count(("await_human_approval", "interrupted")) == 1  # not repeated on resume


def test_the_decision_is_recorded_exactly_once_with_the_reviewer(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)

    api.approve(run_id, reviewer="alice", comment="Ship it.")

    (approval,) = api.repository().list_approvals(run_id)
    assert (approval.approved, approval.reviewer, approval.comment) == (True, "alice", "Ship it.")


def test_the_comment_is_optional(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)

    response = api.client.post(
        f"/api/v1/runs/{run_id}/approve", json={"approved": True, "reviewer": "alice"}
    )

    assert response.status_code == 200
    assert api.repository().list_approvals(run_id)[0].comment is None


def test_secrets_in_the_comment_are_not_stored_or_echoed(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    secret = "ghp_abcdEFGH1234567890"

    response = api.approve(run_id, comment=f"my token is {secret}")

    assert secret not in response.text
    stored = api.repository().list_approvals(run_id)[0].comment or ""
    assert secret not in stored and "***REDACTED***" in stored


# --- approve: rejecting -----------------------------------------------------------------------


def test_rejecting_ends_the_run_without_pushing_or_opening_a_pr(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)

    response = api.approve(run_id, **REJECT)

    assert response.status_code == 200
    assert response.json() == {
        "run_id": run_id,
        "status": "rejected",
        "branch_name": None,
        "pr_url": None,
        "error_message": None,
    }
    assert remote_branches(api.remote) == ["main"]
    assert api.github.open_pull_request.call_count == 0
    (approval,) = api.repository().list_approvals(run_id)
    assert (approval.approved, approval.reviewer) == (False, "bob")
    assert api.detail(run_id)["status"] == "rejected"


# --- approve: states that are not "waiting for approval" -> 409 ------------------------------


def _set_status(api: Api, run_id: str, status: RunStatus) -> None:
    api.repository().update_run(run_id, status=status)


@pytest.mark.parametrize(
    "status",
    [
        RunStatus.QUEUED,
        RunStatus.RUNNING,
        RunStatus.COMPLETED,
        RunStatus.REJECTED,
        RunStatus.FAILED,
    ],
)
def test_approving_a_run_in_any_other_state_is_409_and_changes_nothing(
    make_api: Any, status: RunStatus
) -> None:
    api = make_api()
    run_id = paused_run(api)
    _set_status(api, run_id, status)

    response = api.approve(run_id)

    assert response.status_code == 409
    assert f"'{status.value}'" in response.json()["detail"]
    assert api.detail(run_id)["status"] == status.value
    assert api.repository().list_approvals(run_id) == []  # no decision was recorded
    assert api.github.open_pull_request.call_count == 0
    assert remote_branches(api.remote) == ["main"]


def test_a_cancelled_run_cannot_be_approved(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    api.repository().transition_status(run_id, [RunStatus.AWAITING_APPROVAL], RunStatus.CANCELLED)

    assert api.approve(run_id).status_code == 409
    assert api.github.open_pull_request.call_count == 0


def test_approving_twice_creates_one_pr_and_the_second_request_gets_409(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)

    first = api.approve(run_id)
    second = api.approve(run_id)

    assert (first.status_code, second.status_code) == (200, 409)
    assert "'completed'" in second.json()["detail"]
    assert api.github.open_pull_request.call_count == 1
    assert len(api.repository().list_approvals(run_id)) == 1


def test_a_rejected_run_cannot_be_approved_afterwards(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    api.approve(run_id, **REJECT)

    assert api.approve(run_id).status_code == 409
    assert api.github.open_pull_request.call_count == 0
    assert remote_branches(api.remote) == ["main"]


def test_concurrent_approvals_open_exactly_one_pull_request(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    barrier = threading.Barrier(6)

    def approve() -> int:
        barrier.wait()
        return int(api.approve(run_id).status_code)

    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        codes = sorted(f.result() for f in [pool.submit(approve) for _ in range(6)])

    assert codes == [200] + [409] * 5
    assert api.github.open_pull_request.call_count == 1
    assert len(api.repository().list_approvals(run_id)) == 1
    assert api.detail(run_id)["status"] == "completed"


def test_approving_an_unknown_run_is_404(make_api: Any) -> None:
    api = make_api()

    response = api.approve("00000000-0000-0000-0000-000000000000")

    assert response.status_code == 404
    assert "not found" in response.json()["detail"].lower()


# --- approve: invalid requests -> 422, and the run keeps waiting ------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"reviewer": "alice"},
        {"approved": True},
        {"approved": "yes", "reviewer": "alice"},
        {"approved": "true", "reviewer": "alice"},
        {"approved": 1, "reviewer": "alice"},
        {"approved": None, "reviewer": "alice"},
        {"approved": True, "reviewer": ""},
        {"approved": True, "reviewer": "   "},
        {"approved": True, "reviewer": "r" * 129},
        {"approved": True, "reviewer": "alice", "comment": "c" * 2001},
        {"approved": True, "reviewer": "alice", "comment": 5},
        {"approved": True, "reviewer": "alice", "role": "admin"},
        {"approved": True, "reviewer": "alice", "status": "completed"},
        {},
    ],
)
def test_an_invalid_decision_is_422_and_the_run_keeps_waiting(
    make_api: Any, body: dict[str, Any]
) -> None:
    api = make_api()
    run_id = paused_run(api)

    response = api.client.post(f"/api/v1/runs/{run_id}/approve", json=body)

    assert response.status_code == 422
    assert api.detail(run_id)["status"] == "awaiting_approval"
    assert api.repository().list_approvals(run_id) == []
    assert api.github.open_pull_request.call_count == 0
    assert remote_branches(api.remote) == ["main"]


def test_a_valid_decision_still_works_after_an_invalid_one(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    api.client.post(f"/api/v1/runs/{run_id}/approve", json={"approved": "maybe", "reviewer": "a"})

    assert api.approve(run_id).status_code == 200
    assert api.detail(run_id)["status"] == "completed"


@pytest.mark.parametrize(
    "request_kwargs",
    [
        {"content": "not json", "headers": {"content-type": "application/json"}},
        {"content": "[]", "headers": {"content-type": "application/json"}},
        {"data": {"approved": "true", "reviewer": "alice"}},
        {},
    ],
)
def test_malformed_bodies_are_422(make_api: Any, request_kwargs: dict[str, Any]) -> None:
    api = make_api()
    run_id = paused_run(api)

    response = api.client.post(f"/api/v1/runs/{run_id}/approve", **request_kwargs)

    assert response.status_code == 422
    assert api.detail(run_id)["status"] == "awaiting_approval"


def test_validation_happens_before_the_run_is_looked_up(make_api: Any) -> None:
    api = make_api()

    response = api.client.post("/api/v1/runs/anything/approve", json={"approved": "yes"})

    assert response.status_code == 422


# --- approve: things that go wrong after the decision -----------------------------------------


def test_a_pr_failure_after_the_push_is_reported_with_the_branch(make_api: Any) -> None:
    github = fake_github()
    api = make_api(github=github)
    run_id = paused_run(api)
    github.open_pull_request.side_effect = GitHubClientError("HTTP 422: already exists")

    response = api.approve(run_id)

    assert response.status_code == 200  # the decision itself was processed
    body = response.json()
    assert body["status"] == "failed"
    assert body["branch_name"] == branch_for(run_id) and body["pr_url"] is None
    assert (
        f"Branch {branch_for(run_id)} was pushed but the pull request could not be opened"
        in (body["error_message"])
    )
    assert branch_for(run_id) in remote_branches(api.remote)
    assert api.detail(run_id)["status"] == "failed"


def test_changing_the_workspace_after_the_pause_blocks_the_push(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    patched = Path(WorkspaceManager(api.remote.parent / "ws").attach(run_id)) / "pagination.py"
    patched.write_text(patched.read_text() + "\nimport os  # added after review\n")

    response = api.approve(run_id)

    assert response.json()["status"] == "failed"
    assert "changed after the patch was approved" in response.json()["error_message"]
    assert remote_branches(api.remote) == ["main"]
    assert api.github.open_pull_request.call_count == 0


def test_a_configuration_problem_at_approval_time_fails_the_run_with_a_message(
    tmp_path: Path, make_api: Any
) -> None:
    api = make_api()
    run_id = paused_run(api)
    executor = api.client.app.state.executor  # type: ignore[attr-defined]

    def broken(_repository: Any, _user_id: Any = None) -> Any:
        raise GitHubClientError("GITHUB_TOKEN is not set")

    executor._deps_factory = broken

    response = api.approve(run_id)

    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert "GITHUB_TOKEN is not set" in response.json()["error_message"]
    assert api.github.open_pull_request.call_count == 0


def test_the_decision_survives_a_server_restart(make_api: Any) -> None:
    first = make_api()
    run_id = paused_run(first)

    second = make_api(llm=scripted_llm())  # a new server: new app, executor and checkpointer
    response = second.approve(run_id)

    assert response.status_code == 200 and response.json()["status"] == "completed"
    assert branch_for(run_id) in remote_branches(second.remote)
    assert second.llm.calls == []  # the work was not redone


# --- the executor's real resume(), without mocks -----------------------------------------------


def test_resume_answers_not_paused_for_a_run_that_is_not_at_the_gate(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    api.approve(run_id)  # the run is now finished
    executor = api.client.app.state.executor  # type: ignore[attr-defined]

    outcome = executor.resume(run_id, dict(APPROVE))

    assert outcome == "not_paused"
    assert api.github.open_pull_request.call_count == 1  # no second pull request
    assert len(api.repository().list_approvals(run_id)) == 1


def test_resume_answers_not_paused_for_a_run_that_never_started(make_api: Any) -> None:
    api = make_api()
    run = api.repository().create_run("https://github.com/octocat/hello-world", 42)
    executor = api.client.app.state.executor  # type: ignore[attr-defined]

    assert executor.resume(run.id, dict(APPROVE)) == "not_paused"
    assert api.github.open_pull_request.call_count == 0


def test_resume_answers_paused_again_when_the_workflow_rejects_the_answer(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    executor = api.client.app.state.executor  # type: ignore[attr-defined]

    outcome = executor.resume(run_id, {"approved": "maybe", "reviewer": "alice"})

    assert outcome == "paused_again"
    assert api.github.open_pull_request.call_count == 0
    assert api.repository().list_approvals(run_id) == []


def test_resume_answers_finished_once_the_decision_is_applied(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    executor = api.client.app.state.executor  # type: ignore[attr-defined]

    assert executor.resume(run_id, dict(REJECT)) == "finished"
    assert api.detail(run_id)["status"] == "rejected"


def test_resume_never_raises_even_when_the_checkpoints_are_gone(make_api: Any) -> None:
    api = make_api()
    run = api.repository().create_run("https://github.com/octocat/hello-world", 42)
    api.repository().transition_status(run.id, [RunStatus.QUEUED], RunStatus.AWAITING_APPROVAL)

    response = api.approve(run.id)  # claims the run, then finds no paused workflow

    assert response.status_code == 409
    assert "try again" in response.json()["detail"]
    assert api.detail(run.id)["status"] == "awaiting_approval"  # handed back, not stuck running


# --- approve: guards in the HTTP layer --------------------------------------------------------


def test_a_run_that_is_not_yet_at_the_gate_is_409_and_handed_back(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    executor = api.client.app.state.executor  # type: ignore[attr-defined]
    api.client.app.state.executor = MagicMock(  # type: ignore[attr-defined]
        resume=MagicMock(return_value="not_paused"), spec=executor
    )

    response = api.approve(run_id)

    assert response.status_code == 409
    assert "try again" in response.json()["detail"]
    assert api.detail(run_id)["status"] == "awaiting_approval"  # released: the reviewer can retry


def test_a_decision_the_workflow_does_not_accept_releases_the_run(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    executor = api.client.app.state.executor  # type: ignore[attr-defined]
    api.client.app.state.executor = MagicMock(  # type: ignore[attr-defined]
        resume=MagicMock(return_value="paused_again"), spec=executor
    )

    response = api.approve(run_id)

    assert response.status_code == 500
    assert api.detail(run_id)["status"] == "awaiting_approval"


# --- cancel -----------------------------------------------------------------------------------


def test_cancelling_a_queued_run(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    _set_status(api, run_id, RunStatus.QUEUED)

    response = api.cancel(run_id)

    assert response.status_code == 200
    assert response.json() == {"run_id": run_id, "status": "cancelled"}
    assert api.detail(run_id)["status"] == "cancelled"


def test_cancelling_a_running_run_deletes_its_workspace(tmp_path: Path, make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    _set_status(api, run_id, RunStatus.RUNNING)
    workspace = tmp_path / "ws" / run_id
    assert workspace.is_dir()

    response = api.cancel(run_id)

    assert response.status_code == 200
    assert not workspace.exists()


def test_cancel_is_recorded_in_the_event_log(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    _set_status(api, run_id, RunStatus.RUNNING)

    api.cancel(run_id)

    last = api.events(run_id)[-1]
    assert (last["node_name"], last["event_type"], last["message"]) == (
        "api",
        "cancelled",
        "Run cancelled by request",
    )
    assert re.match(ISO_Z, last["created_at"])


def test_a_run_waiting_for_approval_is_not_cancelled_it_is_rejected_instead(
    make_api: Any,
) -> None:
    api = make_api()
    run_id = paused_run(api)

    response = api.cancel(run_id)

    assert response.status_code == 409
    assert "approved=false" in response.json()["detail"]
    assert api.detail(run_id)["status"] == "awaiting_approval"
    assert api.approve(run_id, **REJECT).json()["status"] == "rejected"  # the suggested route works


@pytest.mark.parametrize(
    "status", [RunStatus.COMPLETED, RunStatus.REJECTED, RunStatus.FAILED, RunStatus.CANCELLED]
)
def test_a_finished_run_cannot_be_cancelled(make_api: Any, status: RunStatus) -> None:
    api = make_api()
    run_id = paused_run(api)
    _set_status(api, run_id, status)

    response = api.cancel(run_id)

    assert response.status_code == 409
    assert f"'{status.value}'" in response.json()["detail"]
    assert api.detail(run_id)["status"] == status.value


def test_cancelling_twice_gives_409_the_second_time(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    _set_status(api, run_id, RunStatus.RUNNING)

    assert api.cancel(run_id).status_code == 200
    assert api.cancel(run_id).status_code == 409


def test_cancelling_an_unknown_run_is_404(make_api: Any) -> None:
    api = make_api()

    assert api.cancel("00000000-0000-0000-0000-000000000000").status_code == 404


def test_a_workspace_that_cannot_be_deleted_does_not_fail_the_cancel(
    make_api: Any, caplog: pytest.LogCaptureFixture
) -> None:
    def cannot_delete(_run_id: str) -> None:
        raise PermissionError("file is locked")

    api = make_api(cleanup=cannot_delete)
    run_id = paused_run(api)
    _set_status(api, run_id, RunStatus.RUNNING)

    response = api.cancel(run_id)

    assert response.status_code == 200
    assert api.detail(run_id)["status"] == "cancelled"
    assert "Could not delete the workspace" in caplog.text


def test_cancelled_runs_appear_under_the_cancelled_status_filter(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    _set_status(api, run_id, RunStatus.RUNNING)
    api.cancel(run_id)

    listing = api.client.get("/api/v1/runs", params={"status": "cancelled"}).json()

    assert [item["run_id"] for item in listing["items"]] == [run_id]


# --- cancel stops a run that is still working -------------------------------------------------


def test_a_run_cancelled_before_its_background_task_starts_does_no_work(make_api: Any) -> None:
    llm = scripted_llm()
    api = make_api(llm=llm)
    run = api.repository().create_run("https://github.com/octocat/hello-world", 42)
    assert api.cancel(run.id).status_code == 200

    api.client.app.state.executor.execute(run.id)  # type: ignore[attr-defined]

    assert_stopped_cleanly(api, run.id)
    assert llm.calls == [] and api.github.fetch_issue.call_count == 0
    assert api.sandbox.run_tests.call_count == 0


def assert_stopped_cleanly(api: Api, run_id: str) -> None:
    """The run ended through the graph's own failure end, not through a crash.

    A crash would be caught by the executor and recorded as ``Unexpected error: ...`` with an
    event from the ``executor`` node; a clean stop leaves ``Run was cancelled``.
    """
    detail = api.detail(run_id)
    assert detail["status"] == "cancelled"
    assert detail["error_message"] == "Run was cancelled"
    assert "executor" not in {e["node_name"] for e in api.events(run_id)}


def _cancel_during(api: Api, run_id_holder: dict[str, str]) -> Any:
    def cancel_now(*_args: Any, **_kwargs: Any) -> None:
        api.repository().transition_status(
            run_id_holder["id"], [RunStatus.QUEUED, RunStatus.RUNNING], RunStatus.CANCELLED
        )

    return cancel_now


def test_a_run_cancelled_mid_flight_stops_at_the_next_step_and_stays_cancelled(
    make_api: Any,
) -> None:
    llm = scripted_llm(dict(PLAN))
    github = fake_github()
    api = make_api(llm=llm, github=github)
    holder: dict[str, str] = {}
    original = github.fetch_issue.return_value
    cancel = _cancel_during(api, holder)

    def fetch_then_get_cancelled(*_a: Any, **_k: Any) -> Any:
        cancel()  # the cancel request arrives while the first step is running
        return original

    github.fetch_issue.side_effect = fetch_then_get_cancelled
    github.open_pull_request.return_value = PR_URL
    created = api.repository().create_run("https://github.com/octocat/hello-world", 42)
    holder["id"] = created.id

    api.client.app.state.executor.execute(created.id)  # type: ignore[attr-defined]

    assert_stopped_cleanly(api, created.id)  # "cancelled": not "failed", not "awaiting_approval"
    assert llm.calls == []  # nothing after the step that was running
    assert api.sandbox.run_tests.call_count == 0
    assert remote_branches(api.remote) == ["main"]
    skipped = [e for e in api.events(created.id) if e["event_type"] == "cancelled"]
    assert skipped and skipped[0]["node_name"] == "explore_repo"


def test_a_step_that_fails_because_its_workspace_vanished_in_a_cancel_is_not_a_failure(
    make_api: Any,
) -> None:
    # The live scenario: the cancel deletes the clone while explore_repo is still working on it.
    api = make_api()
    created = api.repository().create_run("https://github.com/octocat/hello-world", 42)
    executor = api.client.app.state.executor  # type: ignore[attr-defined]
    original_factory = executor._deps_factory

    def factory(repository: Any, user_id: Any = None) -> Any:
        deps = original_factory(repository, user_id)

        def cancelled_then_gone(*_a: Any, **_k: Any) -> Any:
            api.repository().transition_status(
                created.id, [RunStatus.QUEUED, RunStatus.RUNNING], RunStatus.CANCELLED
            )
            raise PatchApplicationError("the workspace was deleted")

        deps.workspace.list_files = cancelled_then_gone  # type: ignore[method-assign]
        return deps

    executor._deps_factory = factory

    executor.execute(created.id)

    assert_stopped_cleanly(api, created.id)
    pairs = [(e["node_name"], e["event_type"]) for e in api.events(created.id)]
    assert ("explore_repo", "cancelled") in pairs
    assert ("explore_repo", "failed") not in pairs
    assert api.sandbox.run_tests.call_count == 0


def test_a_crash_in_a_cancelled_run_is_not_recorded_as_a_failure_by_the_executor(
    make_api: Any,
) -> None:
    api = make_api()
    created = api.repository().create_run("https://github.com/octocat/hello-world", 42)
    assert api.cancel(created.id).status_code == 200
    executor = api.client.app.state.executor  # type: ignore[attr-defined]

    def explode(_repository: Any, _user_id: Any = None) -> Any:
        raise RuntimeError("something broke after the cancel")

    executor._deps_factory = explode

    executor.execute(created.id)  # the last-resort handler runs; it must leave the cancel alone

    detail = api.detail(created.id)
    assert detail["status"] == "cancelled"
    assert detail["error_message"] is None  # no "Unexpected error" written over a user's cancel
    assert "executor" not in {e["node_name"] for e in api.events(created.id)}


def test_a_run_cancelled_just_before_the_gate_does_not_wait_for_approval(
    tmp_path: Path, make_api: Any
) -> None:
    api = make_api()
    holder: dict[str, str] = {}
    cancel = _cancel_during(api, holder)
    api.sandbox.run_tests.side_effect = lambda *a, **k: (cancel(), sandbox_result(True))[1]
    created = api.repository().create_run("https://github.com/octocat/hello-world", 42)
    holder["id"] = created.id

    api.client.app.state.executor.execute(created.id)  # type: ignore[attr-defined]

    assert_stopped_cleanly(api, created.id)
    assert api.approve(created.id).status_code == 409  # there is nothing to approve
    # The cancel came from the database, not the API, so only the graph's own end can clean up.
    assert not (tmp_path / "ws" / created.id).exists()
    assert api.github.open_pull_request.call_count == 0
    names = [(e["node_name"], e["event_type"]) for e in api.events(created.id)]
    assert ("await_human_approval", "interrupted") not in names
    assert not [n for n in names if n[0] in {"mark_rejected", "create_pr"}]
    assert ("await_human_approval", "cancelled") in names


def test_a_cancel_between_approval_and_the_push_stops_the_pull_request(make_api: Any) -> None:
    api = make_api()
    run_id = paused_run(api)
    repository = api.repository()
    repository.transition_status(run_id, [RunStatus.AWAITING_APPROVAL], RunStatus.RUNNING)
    cancel_when_deciding = api.client.app.state.executor  # type: ignore[attr-defined]
    original_resume = cancel_when_deciding.resume

    def resume_after_cancel(rid: str, answer: dict[str, Any]) -> Any:
        repository.transition_status(rid, [RunStatus.RUNNING], RunStatus.CANCELLED)
        return original_resume(rid, answer)

    cancel_when_deciding.resume = resume_after_cancel
    repository.transition_status(run_id, [RunStatus.RUNNING], RunStatus.AWAITING_APPROVAL)

    response = api.approve(run_id)

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert api.github.open_pull_request.call_count == 0
    assert remote_branches(api.remote) == ["main"]  # the push never happened


# --- OpenAPI ---------------------------------------------------------------------------------


def test_the_new_endpoints_document_their_error_responses(make_api: Any) -> None:
    api = make_api()

    paths = api.client.get("/openapi.json").json()["paths"]

    approve = paths["/api/v1/runs/{run_id}/approve"]["post"]["responses"]
    cancel = paths["/api/v1/runs/{run_id}/cancel"]["post"]["responses"]
    assert approve.keys() >= {"200", "404", "409", "422"}
    assert cancel.keys() >= {"200", "404", "409", "422"}
