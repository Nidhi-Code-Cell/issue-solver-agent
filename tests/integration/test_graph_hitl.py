"""Human-in-the-loop graph tests: pause, SQLite checkpoint persistence, approve and reject.

Real parts: the compiled LangGraph, a SQLite checkpoint file, git workspaces, a bare git remote
that accepts pushes, and the run database. Faked: the LLM, the sandbox and the GitHub API.
"""

import contextlib
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from langgraph.types import Command
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from issue_solver.agent.graph import (
    GRAPH_RECURSION_LIMIT,
    build_graph,
    initial_state,
    thread_config,
)
from issue_solver.agent.nodes.common import NodeDeps
from issue_solver.core.config import Settings
from issue_solver.core.exceptions import GitHubClientError, SandboxError
from issue_solver.db.checkpointer import create_checkpointer
from issue_solver.db.models import Base
from issue_solver.db.repository import RunRepository
from issue_solver.db.session import SessionLocal, create_db_engine
from node_support import (
    FIX_EDIT,
    PLAN,
    REPO_URL,
    RUN_ID,
    build_deps,
    content_based_sandbox,
    events_of,
    fake_github,
    fake_sandbox,
    issue_context,
    local_workspace,
    make_bare_remote,
    make_origin,
    remote_branches,
    remote_file,
    sandbox_result,
    scripted_llm,
)

PR_URL = "https://github.com/octocat/hello-world/pull/99"
BRANCH = f"fix/issue-42-{RUN_ID[:8]}"
FIXED_LINE = "    end = start + page_size\n"
DIAGNOSIS = dict(PLAN)
ANALYSIS = {"analysis": "Still short.", "next_steps": "Fix it."}
GOOD_PATCH = {"edits": [FIX_EDIT]}
WRONG_PATCH = {"edits": [{**FIX_EDIT, "replace": "    end = start + page_size - 2\n"}]}
APPROVE = {"approved": True, "reviewer": "alice", "comment": "Looks clean."}


class Env:
    """One 'process': fresh checkpointer, workspace manager, database session and deps."""

    def __init__(self, tmp_path: Path, remote: Path, engine: Engine, llm: Any, **kwargs: Any):
        settings = Settings(  # type: ignore[call-arg]
            _env_file=None,
            database_url=f"sqlite:///{tmp_path / 'app.db'}",
            checkpoint_db_path=tmp_path / "checkpoints.db",
        )
        self.session: Session = SessionLocal(bind=engine)
        self.repository = RunRepository(self.session)
        self.workspace, _ = local_workspace(tmp_path / "ws", remote)
        self.github: MagicMock = kwargs.pop("github", None) or fake_github()
        self.github.open_pull_request.return_value = PR_URL
        sandbox = kwargs.pop("sandbox", None) or content_based_sandbox(tmp_path / "ws", FIXED_LINE)
        self.sandbox = sandbox
        self.llm = llm
        self.deps: NodeDeps = build_deps(
            self.repository, self.workspace, llm=llm, github=self.github, sandbox=sandbox, **kwargs
        )
        self.checkpointer = create_checkpointer(settings)
        self.graph = build_graph(self.deps, self.checkpointer)
        self.config = thread_config(RUN_ID)

    def start(self, **overrides: Any) -> dict[str, Any]:
        state = initial_state(run_id=RUN_ID, repo_url=REPO_URL, issue_number=42, **overrides)
        return dict(self.graph.invoke(state, self.config))

    def resume(self, answer: Any) -> dict[str, Any]:
        return dict(self.graph.invoke(Command(resume=answer), self.config))

    def paused_at(self) -> tuple[str, ...]:
        return tuple(self.graph.get_state(self.config).next)

    def close(self) -> None:
        self.session.close()


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'app.db'}")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    return make_bare_remote(make_origin(tmp_path / "origin"), tmp_path / "remote.git")


@pytest.fixture
def envs(tmp_path: Path, remote: Path, engine: Engine) -> Iterator[Any]:
    created: list[Env] = []

    def make(llm: Any, **kwargs: Any) -> Env:
        env = Env(tmp_path, remote, engine, llm, **kwargs)
        created.append(env)
        return env

    # The run row must exist before the graph starts, as POST /runs will create it.
    with SessionLocal(bind=engine) as seed:
        RunRepository(seed).create_run(REPO_URL, 42, run_id=RUN_ID)
    yield make
    for env in created:
        env.close()


def happy_llm() -> Any:
    return scripted_llm(DIAGNOSIS, GOOD_PATCH)


def reload_run(env: Env) -> Any:
    env.session.expire_all()
    return env.repository.get_run(RUN_ID)


# --- pause -----------------------------------------------------------------------------------


def test_graph_runs_to_the_gate_and_pauses_without_touching_github(envs: Any, remote: Path) -> None:
    env = envs(happy_llm())

    result = env.start()

    assert env.paused_at() == ("await_human_approval",)
    assert result["__interrupt__"], "the run must report that it is waiting for a human"
    assert env.github.open_pull_request.call_count == 0
    assert remote_branches(remote) == ["main"]  # nothing pushed before approval
    run = reload_run(env)
    assert run.status == "awaiting_approval"
    assert run.pr_url is None and run.branch_name is None
    assert run.test_passed is True
    assert "+    end = start + page_size" in (run.diff_patch or "")


def test_the_pause_shows_the_reviewer_the_plan_the_diff_and_the_test_result(envs: Any) -> None:
    env = envs(happy_llm())

    result = env.start()

    payload = result["__interrupt__"][0].value
    assert payload["run_id"] == RUN_ID
    assert payload["root_cause"] == "end index subtracts one"
    assert payload["implementation_plan"].startswith("1. remove")
    assert "+    end = start + page_size" in payload["diff_patch"]
    assert payload["test_summary"] == "saw: end = start + page_size"
    assert '"approved"' in payload["answer_format"]


def test_the_event_log_records_the_pause(envs: Any) -> None:
    env = envs(happy_llm())

    env.start()

    assert events_of(env.repository, "await_human_approval") == [
        ("await_human_approval", "interrupted", "Tests passed; waiting for human approval"),
    ]


# --- approve ---------------------------------------------------------------------------------


def test_approval_pushes_a_feature_branch_and_opens_the_pr(envs: Any, remote: Path) -> None:
    env = envs(happy_llm())
    env.start()

    final = env.resume(APPROVE)

    assert env.paused_at() == ()
    assert final["branch_name"] == BRANCH
    assert final["pr_url"] == PR_URL
    assert final["human_approved"] is True
    assert final["human_comment"] == "Looks clean."
    assert remote_branches(remote) == sorted(["main", BRANCH])
    assert FIXED_LINE in remote_file(remote, BRANCH, "pagination.py")
    assert "page_size - 1" in remote_file(remote, "main", "pagination.py")  # main untouched
    run = reload_run(env)
    assert run.status == "completed"
    assert run.branch_name == BRANCH and run.pr_url == PR_URL


def test_the_pull_request_content_and_the_only_github_calls(envs: Any) -> None:
    env = envs(happy_llm())
    env.start()

    env.resume(APPROVE)

    env.github.open_pull_request.assert_called_once()
    repo_url, branch, title, body = env.github.open_pull_request.call_args.args
    assert (repo_url, branch) == (REPO_URL, BRANCH)
    assert title == "Fix #42: paginate() drops the last item"
    assert body.startswith("Closes #42")
    assert "end index subtracts one" in body
    assert "Status: **Passed**" in body
    # The agent may read the issue and open a PR. It has no other GitHub capability.
    assert {c[0] for c in env.github.method_calls} == {"fetch_issue", "open_pull_request"}


def test_approval_is_recorded_for_audit_exactly_once(envs: Any) -> None:
    env = envs(happy_llm())
    env.start()

    env.resume(
        {"approved": True, "reviewer": "  alice\n", "comment": "token ghp_abcdEFGH1234567890"}
    )

    (approval,) = env.repository.list_approvals(RUN_ID)
    assert approval.approved is True
    assert approval.reviewer == "alice"
    assert "ghp_abcdEFGH1234567890" not in (approval.comment or "")
    assert "***REDACTED***" in (approval.comment or "")
    resumed = [e for e in events_of(env.repository) if e[1] == "resumed"]
    assert resumed == [("await_human_approval", "resumed", "Run approved by alice")]


def test_the_commit_on_the_remote_is_authored_by_the_agent(envs: Any, remote: Path) -> None:
    env = envs(happy_llm())
    env.start()
    env.resume(APPROVE)

    log = subprocess.run(
        ["git", "log", "-1", "--format=%an|%s", BRANCH],
        cwd=remote,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    assert log == "Issue Solver Agent|fix: resolve issue #42: paginate() drops the last item"


def test_rerunning_the_gate_on_resume_does_not_repeat_its_side_effects(envs: Any) -> None:
    # LangGraph re-runs the node from its first line on every resume. The pause must still be
    # logged once, and the run must pass through "awaiting_approval" exactly once.
    env = envs(happy_llm())
    env.start()
    env.resume({"approved": "not yet"})  # a bad answer: the node runs a second time
    env.resume(APPROVE)  # and a third time

    gate_events = [e[1] for e in events_of(env.repository, "await_human_approval")]

    assert gate_events.count("interrupted") == 1
    assert gate_events.count("resumed") == 1
    assert len(env.repository.list_approvals(RUN_ID)) == 1


# --- reject ----------------------------------------------------------------------------------


def test_rejection_ends_the_run_without_pushing_or_opening_a_pr(envs: Any, remote: Path) -> None:
    env = envs(happy_llm())
    env.start()

    final = env.resume({"approved": False, "reviewer": "bob", "comment": "Not this way."})

    assert env.paused_at() == ()
    assert final["human_approved"] is False
    assert final["pr_url"] is None and final["branch_name"] is None
    assert env.github.open_pull_request.call_count == 0
    assert remote_branches(remote) == ["main"]
    run = reload_run(env)
    assert run.status == "rejected"
    assert run.pr_url is None and run.branch_name is None
    (approval,) = env.repository.list_approvals(RUN_ID)
    assert (approval.approved, approval.reviewer, approval.comment) == (
        False,
        "bob",
        "Not this way.",
    )
    assert events_of(env.repository, "mark_rejected")[-1][1] == "completed"


# --- the gate cannot be skipped or tricked ---------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        {"approved": "yes"},
        {"approved": 1},
        {"approved": "true"},
        {"approved": None},
        {},
        "approve",
        1,
    ],
)
def test_an_invalid_answer_never_approves_and_the_run_keeps_waiting(
    envs: Any, remote: Path, answer: Any
) -> None:
    env = envs(happy_llm())
    env.start()

    result = env.resume(answer)

    assert env.paused_at() == ("await_human_approval",)  # asked again, not approved
    assert result["__interrupt__"]
    if answer:  # LangGraph ignores an empty resume value, so there is nothing to complain about
        assert "Invalid answer" in result["__interrupt__"][0].value["error"]
    assert env.github.open_pull_request.call_count == 0
    assert remote_branches(remote) == ["main"]
    assert reload_run(env).status == "awaiting_approval"
    assert env.repository.list_approvals(RUN_ID) == []


def test_a_valid_answer_still_works_after_an_invalid_one(envs: Any, remote: Path) -> None:
    env = envs(happy_llm())
    env.start()
    env.resume({"approved": "maybe"})

    final = env.resume(APPROVE)

    assert final["pr_url"] == PR_URL
    assert BRANCH in remote_branches(remote)
    assert len(env.repository.list_approvals(RUN_ID)) == 1


def test_repeated_invalid_answers_end_in_rejection_never_approval(envs: Any, remote: Path) -> None:
    env = envs(happy_llm())
    env.start()

    final: dict[str, Any] = {}
    for bad in ({"approved": "x"}, {"approved": 2}, {"nope": True}):
        final = env.resume(bad)

    assert env.paused_at() == ()
    assert final["human_approved"] is False
    assert reload_run(env).status == "rejected"
    assert remote_branches(remote) == ["main"]
    (approval,) = env.repository.list_approvals(RUN_ID)
    assert approval.approved is False and approval.reviewer == "system"
    assert "invalid answers" in (approval.comment or "")


def test_extra_keys_in_the_answer_are_ignored_and_a_missing_reviewer_is_unknown(
    envs: Any,
) -> None:
    env = envs(happy_llm())
    env.start()

    env.resume({"approved": True, "run_id": "someone-else", "status": "completed"})

    (approval,) = env.repository.list_approvals(RUN_ID)
    assert approval.reviewer == "unknown"
    assert reload_run(env).status == "completed"


def test_a_second_resume_of_a_finished_run_cannot_open_a_second_pr(envs: Any) -> None:
    env = envs(happy_llm())
    env.start()
    env.resume(APPROVE)
    calls = env.github.open_pull_request.call_count

    with contextlib.suppress(Exception):  # LangGraph may refuse a resume of a finished thread
        env.resume(APPROVE)

    assert env.github.open_pull_request.call_count == calls == 1
    assert len(env.repository.list_approvals(RUN_ID)) == 1


def test_changing_the_workspace_after_the_pause_blocks_the_push(envs: Any, remote: Path) -> None:
    env = envs(happy_llm())
    env.start()
    tampered = Path(env.workspace.repo_path) / "pagination.py"
    tampered.write_text(tampered.read_text() + "\nimport os  # added after review\n")

    final = env.resume(APPROVE)

    assert "changed after the patch was approved" in final["error_message"]
    assert remote_branches(remote) == ["main"]
    assert env.github.open_pull_request.call_count == 0
    assert reload_run(env).status == "failed"


# --- persistence across a process restart ----------------------------------------------------


def test_the_pause_survives_a_restart_and_can_then_be_approved(
    tmp_path: Path, envs: Any, remote: Path
) -> None:
    before = envs(happy_llm())
    before.start()
    assert (tmp_path / "checkpoints.db").stat().st_size > 0

    # A new process: nothing is shared with `before` except files on disk.
    after = envs(scripted_llm())  # an LLM that must never be called again
    assert after.paused_at() == ("await_human_approval",)
    final = after.resume(APPROVE)

    assert final["pr_url"] == PR_URL
    assert after.github.open_pull_request.call_count == 1
    assert before.github.open_pull_request.call_count == 0
    assert FIXED_LINE in remote_file(remote, BRANCH, "pagination.py")
    assert after.llm.calls == []  # resuming does not re-run diagnosis or patching
    assert after.sandbox.run_tests.call_count == 0  # nor re-run the tests


def test_the_pause_survives_a_restart_and_can_then_be_rejected(envs: Any, remote: Path) -> None:
    envs(happy_llm()).start()

    after = envs(scripted_llm())
    final = after.resume({"approved": False, "reviewer": "bob"})

    assert final["human_approved"] is False
    assert remote_branches(remote) == ["main"]
    assert reload_run(after).status == "rejected"


def test_two_runs_have_independent_checkpoints(
    tmp_path: Path, envs: Any, engine: Engine, remote: Path
) -> None:
    other_id = "99999999-aaaa-bbbb-cccc-dddddddddddd"
    with SessionLocal(bind=engine) as seed:
        RunRepository(seed).create_run(REPO_URL, 7, run_id=other_id)
    first = envs(happy_llm())
    first.start()
    other_config = thread_config(other_id)

    assert first.graph.get_state(other_config).next == ()  # run B has no checkpoint at all
    assert first.paused_at() == ("await_human_approval",)


# --- failures never reach the gate -----------------------------------------------------------


def test_a_failed_fetch_ends_at_mark_failed_and_nothing_else_runs(envs: Any) -> None:
    llm = scripted_llm()
    env = envs(llm, github=fake_github(GitHubClientError("GitHub request failed (HTTP 404)")))

    final = env.start()

    assert final["error_message"] == "fetch_issue failed: GitHub request failed (HTTP 404)"
    assert env.paused_at() == ()
    assert llm.calls == []
    assert env.sandbox.run_tests.call_count == 0
    assert reload_run(env).status == "failed"
    nodes_run = {e[0] for e in events_of(env.repository)}
    assert nodes_run == {"fetch_issue"}


def test_a_failed_sandbox_ends_the_run_and_never_asks_a_human(envs: Any) -> None:
    env = envs(happy_llm(), sandbox=fake_sandbox(SandboxError("Is Docker Desktop running?")))

    final = env.start()

    assert "Is Docker Desktop running?" in final["error_message"]
    assert env.paused_at() == ()
    assert "__interrupt__" not in final
    assert reload_run(env).status == "failed"
    assert env.github.open_pull_request.call_count == 0


def test_tests_that_never_pass_never_reach_the_gate(envs: Any, remote: Path) -> None:
    sandbox = content_based_sandbox(Path("unused"), "NEVER PRESENT")
    sandbox.run_tests.side_effect = lambda *a, **k: sandbox_result(False)
    llm = scripted_llm(DIAGNOSIS, WRONG_PATCH, ANALYSIS, WRONG_PATCH)
    env = envs(llm, sandbox=sandbox)

    final = env.start(max_retries=1)

    assert env.paused_at() == ()
    assert "__interrupt__" not in final
    assert "Tests still failing after 1 retry" in final["error_message"]
    assert remote_branches(remote) == ["main"]
    assert env.github.open_pull_request.call_count == 0
    assert reload_run(env).status == "failed"


def test_a_pr_failure_after_the_push_is_reported_with_the_branch_name(
    envs: Any, remote: Path
) -> None:
    github = fake_github()
    env = envs(happy_llm(), github=github)
    env.start()
    github.open_pull_request.side_effect = GitHubClientError("HTTP 422: already exists")

    final = env.resume(APPROVE)

    assert (
        f"Branch {BRANCH} was pushed but the pull request could not be opened"
        in (final["error_message"])
    )
    run = reload_run(env)
    assert run.status == "failed"
    assert run.branch_name == BRANCH  # recorded so a human can open the PR by hand
    assert BRANCH in remote_branches(remote)


def test_a_github_token_is_never_sent_to_a_non_github_remote(envs: Any, remote: Path) -> None:
    env = envs(happy_llm(), token="ghp_supersecrettoken123")
    env.start()

    final = env.resume(APPROVE)

    assert "error_message" in final
    assert "ghp_supersecrettoken123" not in final["error_message"]
    assert remote_branches(remote) == ["main"]
    assert env.github.open_pull_request.call_count == 0


# --- retries use a lot of steps; the default LangGraph limit would stop the run --------------


def test_a_run_with_the_maximum_retries_is_not_cut_off_by_the_step_limit(envs: Any) -> None:
    sandbox = content_based_sandbox(Path("unused"), "NEVER PRESENT")
    sandbox.run_tests.side_effect = lambda *a, **k: sandbox_result(False)
    script: list[Any] = [DIAGNOSIS, WRONG_PATCH]
    for _ in range(10):
        script += [ANALYSIS, WRONG_PATCH]
    env = envs(scripted_llm(*script), sandbox=sandbox)

    final = env.start(max_retries=10)

    assert "Tests still failing after 10 retries" in final["error_message"]
    assert sandbox.run_tests.call_count == 11
    assert GRAPH_RECURSION_LIMIT >= 35  # the steps this run needed; the default of 25 is too few


def test_thread_config_keys_the_checkpoint_by_run_id() -> None:
    config = thread_config("abc")

    assert config["configurable"] == {"thread_id": "abc"}
    assert config["recursion_limit"] == GRAPH_RECURSION_LIMIT


def test_initial_state_has_exactly_the_documented_fields() -> None:
    from issue_solver.agent.state import AgentState

    state = initial_state(run_id="r", repo_url=REPO_URL, issue_number=1)

    assert set(state) == set(AgentState.__annotations__)
    assert state["test_command"] == "pytest" and state["max_retries"] == 3
    assert state["human_approved"] is None and state["error_message"] is None


_ = issue_context  # re-exported helper kept available for readers extending these tests


# --- dependency install phase (TASK-017) -----------------------------------------------------


class InstallingSandbox:
    """A sandbox double with an install phase that really writes ``node_modules`` to disk."""

    def __init__(self, root: Path, install_result: Any = None) -> None:
        self.setup_calls: list[tuple[str, str | None]] = []
        self.test_calls: list[tuple[str, str | None, bool]] = []
        self.mock = content_based_sandbox(root, FIXED_LINE)
        verdict = self.mock.run_tests.side_effect
        self._install_result = install_result

        def install(
            workspace_path: str,
            command: str,
            timeout_seconds: int | None = None,
            image: str | None = None,
        ) -> Any:
            self.setup_calls.append((command, image))
            if self._install_result is not None:
                return self._install_result
            dependency = Path(workspace_path) / "node_modules" / "dep"
            dependency.mkdir(parents=True, exist_ok=True)
            (dependency / "index.js").write_text("module.exports = 1\n")
            (Path(workspace_path) / "package.json").write_text('{"rewritten": "by the install"}\n')
            return sandbox_result(True, output="added 1 package")

        def run(
            workspace_path: str,
            command: str,
            timeout_seconds: int | None = None,
            image: str | None = None,
        ) -> Any:
            present = (Path(workspace_path) / "node_modules" / "dep" / "index.js").exists()
            self.test_calls.append((command, image, present))
            return verdict(workspace_path, command, timeout_seconds)

        self.mock.run_setup.side_effect = install
        self.mock.run_tests.side_effect = run


def _git_ls_tree(remote: Path, branch: str) -> list[str]:
    result = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", branch],
        cwd=remote,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.split()


def test_a_run_without_a_setup_command_never_touches_the_install_phase(
    envs: Any, tmp_path: Path
) -> None:
    sandbox = InstallingSandbox(tmp_path / "ws")
    env = envs(happy_llm(), sandbox=sandbox.mock)

    env.start()

    assert sandbox.setup_calls == []
    assert events_of(env.repository, "setup_sandbox") == []
    assert env.paused_at() == ("await_human_approval",)


def test_the_install_runs_after_diagnosis_and_before_the_first_patch(
    envs: Any, tmp_path: Path
) -> None:
    sandbox = InstallingSandbox(tmp_path / "ws")
    env = envs(happy_llm(), sandbox=sandbox.mock)

    env.start(setup_command="npm ci", sandbox_image="node:20-slim")

    nodes = [e.node_name for e in env.repository.list_events(RUN_ID) if e.event_type == "completed"]
    assert nodes.index("diagnose_and_plan") < nodes.index("setup_sandbox")
    assert nodes.index("setup_sandbox") < nodes.index("generate_and_apply_patch")
    assert sandbox.setup_calls == [("npm ci", "node:20-slim")]
    assert env.paused_at() == ("await_human_approval",)


def test_the_chosen_image_reaches_both_the_install_and_the_tests(envs: Any, tmp_path: Path) -> None:
    sandbox = InstallingSandbox(tmp_path / "ws")
    env = envs(happy_llm(), sandbox=sandbox.mock)

    env.start(setup_command="npm ci", sandbox_image="node:20-slim", test_command="npm test")

    assert sandbox.setup_calls == [("npm ci", "node:20-slim")]
    assert sandbox.test_calls == [("npm test", "node:20-slim", True)]


def test_the_default_image_is_not_named_when_none_was_chosen(envs: Any, tmp_path: Path) -> None:
    sandbox = InstallingSandbox(tmp_path / "ws")
    env = envs(happy_llm(), sandbox=sandbox.mock)

    env.start(setup_command="pip install -r requirements.txt")

    assert sandbox.setup_calls == [("pip install -r requirements.txt", None)]
    assert sandbox.test_calls[0][1] is None


def test_the_install_runs_once_and_a_retry_keeps_the_installed_dependencies(
    envs: Any, tmp_path: Path
) -> None:
    sandbox = InstallingSandbox(tmp_path / "ws")
    env = envs(scripted_llm(DIAGNOSIS, WRONG_PATCH, ANALYSIS, GOOD_PATCH), sandbox=sandbox.mock)

    env.start(setup_command="npm ci")

    assert len(sandbox.setup_calls) == 1  # not once per attempt
    assert len(sandbox.test_calls) == 2  # the wrong patch, then the right one
    assert [present for _, _, present in sandbox.test_calls] == [True, True]
    assert reload_run(env).retry_count == 1


def test_install_leftovers_never_reach_the_diff_the_reviewer_sees(
    envs: Any, tmp_path: Path
) -> None:
    sandbox = InstallingSandbox(tmp_path / "ws")
    env = envs(happy_llm(), sandbox=sandbox.mock)

    env.start(setup_command="npm ci")

    diff = reload_run(env).diff_patch or ""
    assert "+    end = start + page_size" in diff
    assert "node_modules" not in diff
    assert "package.json" not in diff  # also created by the install


def test_install_leftovers_never_reach_the_pushed_branch(
    envs: Any, tmp_path: Path, remote: Path
) -> None:
    sandbox = InstallingSandbox(tmp_path / "ws")
    env = envs(happy_llm(), sandbox=sandbox.mock)
    env.start(setup_command="npm ci")

    env.resume(APPROVE)

    files = _git_ls_tree(remote, BRANCH)
    assert "pagination.py" in files
    assert not [name for name in files if name.startswith("node_modules")]
    assert "package.json" not in files
    assert "end = start + page_size\n" in remote_file(remote, BRANCH, "pagination.py")


def test_a_failed_install_stops_the_run_before_any_patch_is_written(
    envs: Any, tmp_path: Path
) -> None:
    failed = sandbox_result(False, exit_code=1, output="npm ERR! 404 Not Found - GET lodahs")
    sandbox = InstallingSandbox(tmp_path / "ws", install_result=failed)
    # Only the diagnosis is scripted: asking the model for a patch would raise.
    env = envs(scripted_llm(DIAGNOSIS), sandbox=sandbox.mock)

    env.start(setup_command="npm ci")

    run = reload_run(env)
    assert run.status == "failed"
    assert run.error_message is not None
    assert "dependency install failed (exit code 1)" in run.error_message
    assert "404 Not Found" in run.error_message
    assert "npm ERR! 404" in (run.test_output or "")
    assert sandbox.test_calls == []
    assert events_of(env.repository, "generate_and_apply_patch") == []
    assert env.github.open_pull_request.call_count == 0


def test_a_disabled_install_phase_fails_the_run_with_the_reason(envs: Any, tmp_path: Path) -> None:
    sandbox = InstallingSandbox(tmp_path / "ws")
    sandbox.mock.run_setup.side_effect = SandboxError(
        "The dependency install phase is disabled. Set SANDBOX_SETUP_ENABLED=true"
    )
    env = envs(scripted_llm(DIAGNOSIS), sandbox=sandbox.mock)

    env.start(setup_command="npm ci")

    run = reload_run(env)
    assert run.status == "failed"
    assert "SANDBOX_SETUP_ENABLED" in (run.error_message or "")
