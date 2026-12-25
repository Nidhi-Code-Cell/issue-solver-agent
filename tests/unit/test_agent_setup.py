"""The ``setup_sandbox`` node and the graph edge that decides whether it runs (TASK-017)."""

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from issue_solver.agent.graph import _route_after_diagnosis, initial_state
from issue_solver.agent.nodes.setup import setup_sandbox
from issue_solver.core.exceptions import SandboxError
from issue_solver.db.models import RunStatus
from issue_solver.db.repository import RunRepository
from issue_solver.github.workspace import WorkspaceManager
from node_support import (
    RUN_ID,
    build_deps,
    events_of,
    fake_sandbox,
    local_workspace,
    make_origin,
    make_state,
    sandbox_result,
)

REPO = "https://github.com/octocat/hello-world"


@pytest.fixture
def workspace(tmp_path: Path) -> WorkspaceManager:
    manager, _ = local_workspace(tmp_path / "ws", make_origin(tmp_path / "origin"))
    manager.clone_repo(REPO, RUN_ID)
    return manager


def _state(workspace: WorkspaceManager, **overrides: Any) -> Any:
    values: dict[str, Any] = {
        "workspace_path": str(workspace.repo_path),
        "setup_command": "npm ci",
    }
    values.update(overrides)
    return make_state(**values)


def _installing(workspace: WorkspaceManager, result: Any = None) -> MagicMock:
    sandbox = fake_sandbox()

    def install(path: str, command: str, **kwargs: Any) -> Any:
        (Path(path) / "node_modules").mkdir(exist_ok=True)
        (Path(path) / "node_modules" / "dep.js").write_text("1")
        return result or sandbox_result(True, output="added 1 package", duration_seconds=2.5)

    sandbox.run_setup.side_effect = install
    return sandbox


# --- success ---------------------------------------------------------------------------------


def test_a_successful_install_adds_no_state_and_hides_what_it_created(
    workspace: WorkspaceManager, repository: RunRepository
) -> None:
    sandbox = _installing(workspace)
    deps = build_deps(repository, workspace, sandbox=sandbox)

    update = setup_sandbox(_state(workspace), deps)

    assert update == {}
    assert "node_modules" not in workspace.get_diff()
    assert workspace.list_files() == sorted(workspace.list_files())
    assert "node_modules/dep.js" not in workspace.list_files()


def test_the_install_is_called_with_the_workspace_command_and_default_image(
    workspace: WorkspaceManager, repository: RunRepository
) -> None:
    sandbox = _installing(workspace)

    setup_sandbox(_state(workspace), build_deps(repository, workspace, sandbox=sandbox))

    sandbox.run_setup.assert_called_once_with(str(workspace.repo_path), "npm ci", image=None)


def test_a_chosen_image_is_passed_on(
    workspace: WorkspaceManager, repository: RunRepository
) -> None:
    sandbox = _installing(workspace)

    setup_sandbox(
        _state(workspace, sandbox_image="node:20-slim"),
        build_deps(repository, workspace, sandbox=sandbox),
    )

    sandbox.run_setup.assert_called_once_with(
        str(workspace.repo_path), "npm ci", image="node:20-slim"
    )


def test_the_event_log_records_the_install_and_the_time_it_took(
    workspace: WorkspaceManager, repository: RunRepository
) -> None:
    deps = build_deps(repository, workspace, sandbox=_installing(workspace))

    setup_sandbox(_state(workspace), deps)

    assert events_of(repository, "setup_sandbox") == [
        ("setup_sandbox", "started", "setup_sandbox started"),
        (
            "setup_sandbox",
            "completed",
            "Dependencies installed in 2.5s; 1 new path(s) kept out of the diff",
        ),
    ]


# --- failure ---------------------------------------------------------------------------------


def test_a_failed_install_reports_the_exit_code_and_the_last_line_of_its_output(
    workspace: WorkspaceManager, repository: RunRepository
) -> None:
    failed = sandbox_result(
        False, exit_code=1, output="npm WARN old\nnpm ERR! 404 Not Found - GET lodahs\n\n"
    )
    deps = build_deps(repository, workspace, sandbox=_installing(workspace, failed))

    update = setup_sandbox(_state(workspace), deps)

    assert update == {
        "error_message": (
            "setup_sandbox failed: dependency install failed (exit code 1): "
            "npm ERR! 404 Not Found - GET lodahs"
        )
    }
    run = repository.get_run(RUN_ID)
    assert run.status == RunStatus.FAILED.value
    assert "npm WARN old" in (run.test_output or "")


def test_nothing_is_hidden_after_a_failed_install(
    workspace: WorkspaceManager, repository: RunRepository
) -> None:
    failed = sandbox_result(False, exit_code=1, output="boom")
    deps = build_deps(repository, workspace, sandbox=_installing(workspace, failed))

    setup_sandbox(_state(workspace), deps)

    exclude = workspace.repo_path / ".git" / "info" / "exclude"
    assert "node_modules" not in (exclude.read_text() if exclude.exists() else "")


def test_a_failed_install_with_no_output_still_gives_a_clear_message(
    workspace: WorkspaceManager, repository: RunRepository
) -> None:
    failed = sandbox_result(False, exit_code=127, output="")
    deps = build_deps(repository, workspace, sandbox=_installing(workspace, failed))

    update = setup_sandbox(_state(workspace), deps)

    assert (
        update["error_message"] == "setup_sandbox failed: dependency install failed (exit code 127)"
    )


def test_a_timed_out_install_reports_the_timeout(
    workspace: WorkspaceManager, repository: RunRepository
) -> None:
    timed_out = sandbox_result(
        False,
        exit_code=None,
        timed_out=True,
        output="downloading...",
        summary="Setup run timed out after 600s and was killed.",
    )
    deps = build_deps(repository, workspace, sandbox=_installing(workspace, timed_out))

    update = setup_sandbox(_state(workspace), deps)

    assert update["error_message"] == (
        "setup_sandbox failed: Setup run timed out after 600s and was killed."
    )


def test_an_out_of_memory_install_reports_it(
    workspace: WorkspaceManager, repository: RunRepository
) -> None:
    killed = sandbox_result(
        False,
        exit_code=137,
        oom_killed=True,
        summary="Setup run was killed for exceeding the memory limit.",
    )
    deps = build_deps(repository, workspace, sandbox=_installing(workspace, killed))

    update = setup_sandbox(_state(workspace), deps)

    assert "exceeding the memory limit" in update["error_message"]


def test_a_refusal_from_the_runner_becomes_the_failure_reason(
    workspace: WorkspaceManager, repository: RunRepository
) -> None:
    sandbox = fake_sandbox()
    sandbox.run_setup.side_effect = SandboxError("The dependency install phase is disabled.")

    update = setup_sandbox(_state(workspace), build_deps(repository, workspace, sandbox=sandbox))

    assert update == {
        "error_message": "setup_sandbox failed: The dependency install phase is disabled."
    }
    assert repository.get_run(RUN_ID).status == RunStatus.FAILED.value


def test_a_missing_sandbox_runner_is_reported(
    workspace: WorkspaceManager, repository: RunRepository
) -> None:
    update = setup_sandbox(_state(workspace), build_deps(repository, workspace, sandbox=None))

    assert update == {"error_message": "setup_sandbox failed: No sandbox runner is configured"}


def test_a_missing_clone_is_reported_and_nothing_runs(
    workspace: WorkspaceManager, repository: RunRepository
) -> None:
    sandbox = _installing(workspace)

    update = setup_sandbox(
        _state(workspace, workspace_path=""), build_deps(repository, workspace, sandbox=sandbox)
    )

    assert "repository was not cloned" in update["error_message"]
    sandbox.run_setup.assert_not_called()


def test_a_cancelled_run_skips_the_install(
    workspace: WorkspaceManager, repository: RunRepository
) -> None:
    repository.update_run(RUN_ID, status=RunStatus.CANCELLED)
    sandbox = _installing(workspace)

    update = setup_sandbox(_state(workspace), build_deps(repository, workspace, sandbox=sandbox))

    assert update == {"error_message": "Run was cancelled"}
    sandbox.run_setup.assert_not_called()


# --- routing ---------------------------------------------------------------------------------


def test_the_install_step_is_chosen_only_when_there_is_a_setup_command() -> None:
    assert _route_after_diagnosis(make_state(setup_command="npm ci")) == "setup_sandbox"
    assert _route_after_diagnosis(make_state(setup_command="")) == "generate_and_apply_patch"


def test_a_failed_diagnosis_never_starts_the_install() -> None:
    state = make_state(setup_command="npm ci", error_message="diagnose_and_plan failed: boom")
    assert _route_after_diagnosis(state) == "mark_failed"


def test_the_initial_state_carries_the_new_fields_and_defaults_to_none_requested() -> None:
    default = initial_state(run_id=RUN_ID, repo_url=REPO, issue_number=1)
    chosen = initial_state(
        run_id=RUN_ID,
        repo_url=REPO,
        issue_number=1,
        sandbox_image="node:20-slim",
        setup_command="npm ci",
    )
    assert (default["sandbox_image"], default["setup_command"]) == ("", "")
    assert (chosen["sandbox_image"], chosen["setup_command"]) == ("node:20-slim", "npm ci")
