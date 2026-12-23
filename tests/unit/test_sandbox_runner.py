from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from docker.errors import APIError, DockerException, ImageNotFound, NotFound

from issue_solver.core.config import Settings
from issue_solver.core.exceptions import SandboxError
from issue_solver.sandbox import runner as runner_module
from issue_solver.sandbox.runner import (
    CONTAINER_ENV,
    DOCKER_PING_TIMEOUT_SECONDS,
    DOCKER_SLOW_PING_TIMEOUT_SECONDS,
    MAX_CAPTURE_BYTES,
    DockerSandboxRunner,
    docker_is_available,
)

FAILING_OUTPUT = (
    b"FAILED tests/test_x.py::test_a - assert 1 == 2\nE   assert 1 == 2\n=== 1 failed in 0.1s ===\n"
)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        workspace_root=tmp_path / "workspaces",
        sandbox_image="issue-solver-sandbox:latest",
        sandbox_timeout_seconds=30,
        sandbox_mem_limit="256m",
        sandbox_cpu_nano=500_000_000,
        sandbox_pids_limit=32,
    )


@pytest.fixture
def workspace(settings: Settings) -> Path:
    path = settings.workspace_root / "run-1"
    path.mkdir(parents=True)
    return path


def _container(
    exit_code: int = 0, output: bytes = b"1 passed in 0.1s", oom: bool = False
) -> MagicMock:
    container = MagicMock()
    container.wait.return_value = {"StatusCode": exit_code}
    container.logs.return_value = iter([output])
    container.status = "exited"
    container.attrs = {"State": {"OOMKilled": oom, "ExitCode": exit_code}}
    return container


def _client(container: MagicMock | None = None) -> MagicMock:
    client = MagicMock()
    client.containers.run.return_value = container or _container()
    return client


def _runner(settings: Settings, client: MagicMock) -> DockerSandboxRunner:
    return DockerSandboxRunner(settings, client=client)


# --- security flags -------------------------------------------------------------------------


def test_every_security_control_from_security_md_is_passed(
    settings: Settings, workspace: Path
) -> None:
    client = _client()

    _runner(settings, client).run_tests(workspace, "pytest -q")

    args, kwargs = client.containers.run.call_args
    assert args == ("issue-solver-sandbox:latest", ["pytest", "-q"])
    assert kwargs["read_only"] is True
    assert kwargs["tmpfs"] == {"/tmp": "size=64M,noexec,nosuid,nodev"}
    assert kwargs["cap_drop"] == ["ALL"]
    assert kwargs["security_opt"] == ["no-new-privileges:true"]
    assert kwargs["network_mode"] == "none"
    assert kwargs["privileged"] is False
    assert kwargs["user"] == "10001:10001"
    assert kwargs["mem_limit"] == "256m"
    assert kwargs["memswap_limit"] == "256m"
    assert kwargs["nano_cpus"] == 500_000_000
    assert kwargs["pids_limit"] == 32
    assert kwargs["detach"] is True
    assert kwargs["working_dir"] == "/workspace"


def test_only_the_run_workspace_is_mounted_and_read_only(
    settings: Settings, workspace: Path
) -> None:
    client = _client()

    _runner(settings, client).run_tests(workspace, "pytest")

    volumes = client.containers.run.call_args.kwargs["volumes"]
    assert volumes == {str(workspace.resolve()): {"bind": "/workspace", "mode": "ro"}}


def test_no_host_secrets_reach_the_container(
    settings: Settings, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_hostsecret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-hostsecret")
    client = _client()

    _runner(settings, client).run_tests(workspace, "pytest")

    kwargs = client.containers.run.call_args.kwargs
    assert kwargs["environment"] == CONTAINER_ENV
    assert "hostsecret" not in repr(kwargs)
    assert "env_file" not in kwargs
    assert "environment" in kwargs and "GITHUB_TOKEN" not in kwargs["environment"]


def test_container_is_never_started_with_a_shell_string(
    settings: Settings, workspace: Path
) -> None:
    client = _client()

    _runner(settings, client).run_tests(workspace, "pytest -k 'a and b'; rm -rf /")

    command = client.containers.run.call_args.args[1]
    assert isinstance(command, list)
    assert command == ["pytest", "-k", "a and b;", "rm", "-rf", "/"]  # inert arguments, no shell


# --- results --------------------------------------------------------------------------------


def test_passing_run(settings: Settings, workspace: Path) -> None:
    result = _runner(settings, _client(_container(0, b"12 passed in 0.4s"))).run_tests(
        workspace, "pytest"
    )

    assert result.passed is True
    assert result.exit_code == 0
    assert result.timed_out is False
    assert result.oom_killed is False
    assert "12 passed" in result.output
    assert result.summary == ""
    assert result.duration_seconds >= 0


def test_failing_run_has_summary(settings: Settings, workspace: Path) -> None:
    result = _runner(settings, _client(_container(1, FAILING_OUTPUT))).run_tests(
        workspace, "pytest"
    )

    assert result.passed is False
    assert result.exit_code == 1
    assert "FAILED tests/test_x.py::test_a" in result.summary


def test_output_is_sanitized_and_redacted(settings: Settings, workspace: Path) -> None:
    dirty = b"\x1b[31mboom\x1b[0m leaked ghp_abcdEFGH1234567890"

    result = _runner(settings, _client(_container(1, dirty))).run_tests(workspace, "pytest")

    assert "\x1b" not in result.output
    assert "ghp_abcdEFGH1234567890" not in result.output


def test_oom_kill_is_reported(settings: Settings, workspace: Path) -> None:
    result = _runner(settings, _client(_container(137, b"", oom=True))).run_tests(
        workspace, "pytest"
    )

    assert result.passed is False
    assert result.oom_killed is True
    assert "memory limit" in result.summary


def test_logs_are_read_without_following(settings: Settings, workspace: Path) -> None:
    # Following a log blocks until the container exits, which would hang on a stuck container.
    container = _container()

    _runner(settings, _client(container)).run_tests(workspace, "pytest")

    kwargs = container.logs.call_args.kwargs
    assert kwargs["follow"] is False
    assert kwargs["stream"] is True


def test_log_capture_keeps_only_the_tail(settings: Settings, workspace: Path) -> None:
    container = _container()
    big = b"x" * (MAX_CAPTURE_BYTES // 2)
    container.logs.return_value = iter([big, big, big, b"THE-END"])

    result = _runner(settings, _client(container)).run_tests(workspace, "pytest")

    assert result.output.endswith("THE-END")
    assert len(result.output) < 20_000


# --- timeout --------------------------------------------------------------------------------


def _timing_out_container() -> MagicMock:
    container = _container(137, b"hung\n")
    container.wait.side_effect = [requests.exceptions.ReadTimeout("slow"), {"StatusCode": 137}]
    container.status = "running"
    return container


def test_timeout_kills_container_and_reports_failure(settings: Settings, workspace: Path) -> None:
    container = _timing_out_container()

    result = _runner(settings, _client(container)).run_tests(workspace, "pytest", 5)

    assert result.passed is False
    assert result.timed_out is True
    assert result.exit_code is None
    assert "timed out after 5s" in result.summary
    container.kill.assert_called_once()
    container.remove.assert_called_once_with(force=True)


def test_timeout_surfacing_as_connection_error_is_still_a_timeout(
    settings: Settings, workspace: Path
) -> None:
    container = _timing_out_container()
    container.wait.side_effect = [
        requests.exceptions.ConnectionError("Read timed out."),
        {"StatusCode": 137},
    ]

    result = _runner(settings, _client(container)).run_tests(workspace, "pytest", 5)

    assert result.timed_out is True
    container.kill.assert_called_once()


def test_wait_is_called_with_the_timeout(settings: Settings, workspace: Path) -> None:
    container = _container()

    _runner(settings, _client(container)).run_tests(workspace, "pytest", 7)

    container.wait.assert_called_once_with(timeout=7)


def test_default_timeout_comes_from_settings(settings: Settings, workspace: Path) -> None:
    container = _container()

    _runner(settings, _client(container)).run_tests(workspace, "pytest")

    container.wait.assert_called_once_with(timeout=30)


def test_connection_error_after_container_exited_is_not_a_timeout(
    settings: Settings, workspace: Path
) -> None:
    container = _container(3, b"done")
    container.wait.side_effect = requests.exceptions.ConnectionError("blip")
    container.status = "exited"

    result = _runner(settings, _client(container)).run_tests(workspace, "pytest")

    assert result.timed_out is False
    assert result.exit_code == 3
    container.kill.assert_not_called()


def test_kill_failure_on_already_stopped_container_is_tolerated(
    settings: Settings, workspace: Path
) -> None:
    container = _timing_out_container()
    container.kill.side_effect = APIError("not running")

    result = _runner(settings, _client(container)).run_tests(workspace, "pytest", 5)

    assert result.timed_out is True
    container.remove.assert_called_once_with(force=True)


def test_unresponsive_container_after_kill_is_still_removed(
    settings: Settings, workspace: Path
) -> None:
    container = _timing_out_container()
    container.wait.side_effect = [
        requests.exceptions.ReadTimeout("slow"),
        requests.exceptions.ReadTimeout("still slow"),
    ]

    result = _runner(settings, _client(container)).run_tests(workspace, "pytest", 5)

    assert result.timed_out is True
    container.remove.assert_called_once_with(force=True)


# --- cleanup guarantees ---------------------------------------------------------------------


def test_container_removed_after_success_and_failure(settings: Settings, workspace: Path) -> None:
    for exit_code in (0, 1):
        container = _container(exit_code)

        _runner(settings, _client(container)).run_tests(workspace, "pytest")

        container.remove.assert_called_once_with(force=True)


@pytest.mark.parametrize("failing_call", ["wait", "logs"])
def test_container_removed_when_docker_fails_midway(
    settings: Settings, workspace: Path, failing_call: str
) -> None:
    container = _container()
    getattr(container, failing_call).side_effect = DockerException("daemon hiccup")

    with pytest.raises(SandboxError, match="Sandbox execution failed"):
        _runner(settings, _client(container)).run_tests(workspace, "pytest")

    container.remove.assert_called_once_with(force=True)


def test_oom_check_failure_keeps_the_real_result(settings: Settings, workspace: Path) -> None:
    # The OOM check is best-effort: losing it must not discard a finished test run.
    container = _container(1, FAILING_OUTPUT)
    container.reload.side_effect = DockerException("daemon hiccup")

    result = _runner(settings, _client(container)).run_tests(workspace, "pytest")

    assert result.exit_code == 1
    assert result.oom_killed is False
    assert "FAILED tests/test_x.py::test_a" in result.summary
    container.remove.assert_called_once_with(force=True)


def test_unexpected_exception_still_removes_container(settings: Settings, workspace: Path) -> None:
    container = _container()
    container.wait.side_effect = KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        _runner(settings, _client(container)).run_tests(workspace, "pytest")

    container.remove.assert_called_once_with(force=True)


def test_remove_failure_does_not_hide_the_result(settings: Settings, workspace: Path) -> None:
    container = _container(0)
    container.remove.side_effect = APIError("cannot remove")

    result = _runner(settings, _client(container)).run_tests(workspace, "pytest")

    assert result.passed is True


def test_remove_of_already_gone_container_is_ignored(settings: Settings, workspace: Path) -> None:
    container = _container(0)
    container.remove.side_effect = NotFound("gone")

    assert _runner(settings, _client(container)).run_tests(workspace, "pytest").passed is True


def test_container_start_failure_is_wrapped_and_nothing_to_remove(
    settings: Settings, workspace: Path
) -> None:
    client = _client()
    client.containers.run.side_effect = APIError("no such device")

    with pytest.raises(SandboxError, match="Sandbox execution failed"):
        _runner(settings, client).run_tests(workspace, "pytest")


# --- input validation (nothing reaches Docker) ----------------------------------------------


def _assert_rejected_before_docker(
    settings: Settings, path: Path | str, command: str = "pytest", timeout: int | None = None
) -> MagicMock:
    client = _client()
    with pytest.raises(SandboxError):
        _runner(settings, client).run_tests(path, command, timeout)
    client.containers.run.assert_not_called()
    return client


def test_missing_workspace_is_rejected(settings: Settings) -> None:
    _assert_rejected_before_docker(settings, settings.workspace_root / "nope")


def test_workspace_outside_root_is_rejected(settings: Settings, tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()

    _assert_rejected_before_docker(settings, outside)


def test_workspace_root_itself_is_rejected(settings: Settings, workspace: Path) -> None:
    _assert_rejected_before_docker(settings, settings.workspace_root)


def test_nested_directory_inside_a_run_is_rejected(settings: Settings, workspace: Path) -> None:
    nested = workspace / "src"
    nested.mkdir()

    _assert_rejected_before_docker(settings, nested)


def test_dotdot_escape_is_rejected(settings: Settings, workspace: Path, tmp_path: Path) -> None:
    (tmp_path / "secret").mkdir()

    _assert_rejected_before_docker(settings, workspace / ".." / ".." / "secret")


def test_workspace_that_is_a_file_is_rejected(settings: Settings, workspace: Path) -> None:
    file = settings.workspace_root / "file.txt"
    file.write_text("x")

    _assert_rejected_before_docker(settings, file)


def test_symlinked_workspace_is_rejected(settings: Settings, tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = settings.workspace_root / "linked"
    settings.workspace_root.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted on this system")

    _assert_rejected_before_docker(settings, link)


def test_symlink_workspace_check_runs_on_every_platform(
    settings: Settings, workspace: Path
) -> None:
    # Creating real symlinks needs special rights on Windows, so force the condition instead.
    with patch.object(Path, "is_symlink", return_value=True):
        _assert_rejected_before_docker(settings, workspace)


@pytest.mark.parametrize("command", ["", "   ", "''", '""', "pytest 'unclosed", "x" * 257, "a\x00"])
def test_bad_commands_are_rejected(settings: Settings, workspace: Path, command: str) -> None:
    _assert_rejected_before_docker(settings, workspace, command)


@pytest.mark.parametrize("timeout", [0, -1, 3601, 1.5, "10"])
def test_bad_timeouts_are_rejected(settings: Settings, workspace: Path, timeout: Any) -> None:
    _assert_rejected_before_docker(settings, workspace, timeout=timeout)


# --- image and daemon problems --------------------------------------------------------------


def test_missing_image_gives_actionable_error_and_never_pulls(
    settings: Settings, workspace: Path
) -> None:
    client = _client()
    client.images.get.side_effect = ImageNotFound("missing")

    with pytest.raises(SandboxError, match="docker build -t issue-solver-sandbox:latest"):
        _runner(settings, client).run_tests(workspace, "pytest")

    client.images.pull.assert_not_called()
    client.containers.run.assert_not_called()


def test_unreachable_docker_gives_actionable_error(settings: Settings, workspace: Path) -> None:
    client = _client()
    client.images.get.side_effect = requests.exceptions.ConnectionError("pipe missing")

    with pytest.raises(SandboxError, match="Docker Desktop running"):
        _runner(settings, client).run_tests(workspace, "pytest")


def test_docker_client_creation_failure_is_wrapped(settings: Settings) -> None:
    with (
        patch.object(runner_module.docker, "from_env", side_effect=DockerException("no daemon")),
        pytest.raises(SandboxError, match="Cannot create Docker client"),
    ):
        DockerSandboxRunner(settings)


def test_default_client_comes_from_docker_from_env(settings: Settings) -> None:
    with patch.object(runner_module.docker, "from_env") as from_env:
        runner = DockerSandboxRunner(settings)

    from_env.assert_called_once_with()
    assert runner._client is from_env.return_value


# --- docker_is_available (used by GET /health) ----------------------------------------------


def test_docker_is_available_when_the_daemon_answers() -> None:
    with patch.object(runner_module.docker, "from_env") as from_env:
        from_env.return_value.ping.return_value = True

        assert docker_is_available() is True

    from_env.assert_called_once_with(timeout=DOCKER_PING_TIMEOUT_SECONDS)
    from_env.return_value.close.assert_called_once_with()


def test_docker_is_unavailable_when_the_ping_is_negative() -> None:
    with patch.object(runner_module.docker, "from_env") as from_env:
        from_env.return_value.ping.return_value = False

        assert docker_is_available() is False


def test_the_client_is_closed_even_when_the_ping_raises() -> None:
    with patch.object(runner_module.docker, "from_env") as from_env:
        from_env.return_value.ping.side_effect = requests.exceptions.ConnectionError("pipe")

        assert docker_is_available() is False

    from_env.return_value.close.assert_called_once_with()


def test_an_unreachable_daemon_is_reported_with_the_reason(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        patch.object(runner_module.docker, "from_env", side_effect=DockerException("no such pipe")),
        caplog.at_level("WARNING", logger=runner_module.logger.name),
    ):
        assert docker_is_available() is False

    assert "Docker is not available: DockerException: no such pipe" in caplog.text


def test_the_reason_is_bounded_and_secret_free_enough_for_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    long_error = RuntimeError("x" * 5000)
    with (
        patch.object(runner_module.docker, "from_env", side_effect=long_error),
        caplog.at_level("WARNING", logger=runner_module.logger.name),
    ):
        docker_is_available()

    assert len(caplog.text) < 600


def test_a_slow_daemon_gets_one_longer_retry_and_is_then_reported_available() -> None:
    # Seen on Docker Desktop right after it starts: the first answer takes longer than 3 seconds.
    slow = MagicMock()
    slow.ping.side_effect = requests.exceptions.ReadTimeout("Read timed out. (read timeout=3)")
    fast = MagicMock()
    fast.ping.return_value = True

    with patch.object(runner_module.docker, "from_env", side_effect=[slow, fast]) as from_env:
        assert docker_is_available() is True

    assert [c.kwargs["timeout"] for c in from_env.call_args_list] == [
        DOCKER_PING_TIMEOUT_SECONDS,
        DOCKER_SLOW_PING_TIMEOUT_SECONDS,
    ]
    slow.close.assert_called_once_with()  # the first client is not leaked


def test_a_daemon_that_never_answers_is_unavailable_after_exactly_one_retry(
    caplog: pytest.LogCaptureFixture,
) -> None:
    hung = MagicMock()
    hung.ping.side_effect = requests.exceptions.ReadTimeout("Read timed out.")

    with (
        patch.object(runner_module.docker, "from_env", return_value=hung) as from_env,
        caplog.at_level("WARNING", logger=runner_module.logger.name),
    ):
        assert docker_is_available() is False

    assert from_env.call_count == 2
    assert "did not answer in time" in caplog.text


def test_a_missing_daemon_is_reported_immediately_without_waiting_for_a_retry() -> None:
    with patch.object(
        runner_module.docker, "from_env", side_effect=DockerException("pipe not found")
    ) as from_env:
        assert docker_is_available() is False

    assert from_env.call_count == 1


def test_a_refused_connection_is_not_retried() -> None:
    refused = MagicMock()
    refused.ping.side_effect = requests.exceptions.ConnectionError("refused")

    with patch.object(runner_module.docker, "from_env", return_value=refused) as from_env:
        assert docker_is_available() is False

    assert from_env.call_count == 1
    refused.close.assert_called_once_with()


def test_a_connect_timeout_is_also_treated_as_slow_not_down() -> None:
    slow = MagicMock()
    slow.ping.side_effect = requests.exceptions.ConnectTimeout("connect timed out")
    fast = MagicMock()
    fast.ping.return_value = True

    with patch.object(runner_module.docker, "from_env", side_effect=[slow, fast]):
        assert docker_is_available() is True
