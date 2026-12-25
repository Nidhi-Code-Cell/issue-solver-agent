"""Install phase and per-run image (TASK-017). Docker is mocked; nothing here starts a container."""

import os
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from docker.errors import ImageNotFound

from issue_solver.core.config import Settings
from issue_solver.core.exceptions import SandboxError
from issue_solver.sandbox import runner as runner_module
from issue_solver.sandbox.runner import (
    CONTAINER_ENV,
    GIT_DIRECTORY,
    SANDBOX_USER,
    SETUP_PIDS_LIMIT,
    DockerSandboxRunner,
    split_command,
    validate_image,
)

NODE = "node:20-slim"


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "workspace_root": tmp_path / "workspaces",
        "sandbox_image": "issue-solver-sandbox:latest",
        "sandbox_timeout_seconds": 30,
        "sandbox_mem_limit": "256m",
        "sandbox_cpu_nano": 500_000_000,
        "sandbox_pids_limit": 32,
        "sandbox_setup_enabled": True,
        "sandbox_setup_timeout_seconds": 240,
        "sandbox_setup_mem_limit": "768m",
        "allowed_sandbox_images": NODE,
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def workspace(settings: Settings) -> Path:
    path = settings.workspace_root / "run-1"
    path.mkdir(parents=True)
    return path


def _container(exit_code: int = 0, output: bytes = b"added 3 packages") -> MagicMock:
    container = MagicMock()
    container.wait.return_value = {"StatusCode": exit_code}
    container.logs.return_value = iter([output])
    container.status = "exited"
    container.attrs = {"State": {"OOMKilled": False, "ExitCode": exit_code}}
    return container


def _client(container: MagicMock | None = None) -> MagicMock:
    client = MagicMock()
    client.containers.run.return_value = container or _container()
    return client


def _runner(settings: Settings, client: MagicMock) -> DockerSandboxRunner:
    return DockerSandboxRunner(settings, client=client)


def _run_call(client: MagicMock) -> tuple[str, list[str], dict[str, Any]]:
    args, kwargs = client.containers.run.call_args
    return args[0], args[1], kwargs


# --- the settings ----------------------------------------------------------------------------


def test_the_install_phase_is_off_by_default() -> None:
    assert Settings(_env_file=None).sandbox_setup_enabled is False  # type: ignore[call-arg]


def test_allowed_images_always_include_the_builtin_image(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, allowed_sandbox_images="")
    assert settings.allowed_images == frozenset({"issue-solver-sandbox:latest"})


def test_allowed_images_are_split_trimmed_and_blank_entries_dropped(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, allowed_sandbox_images=" node:20-slim , ,maven:3.9 ,")
    assert settings.allowed_images == frozenset(
        {"issue-solver-sandbox:latest", "node:20-slim", "maven:3.9"}
    )


@pytest.mark.parametrize("value", [0, -1, 3601])
def test_the_install_timeout_must_be_sane(tmp_path: Path, value: int) -> None:
    with pytest.raises(ValueError):
        make_settings(tmp_path, sandbox_setup_timeout_seconds=value)


# --- image choice ----------------------------------------------------------------------------


def test_the_default_image_is_used_when_none_is_chosen(settings: Settings, workspace: Path) -> None:
    client = _client()
    _runner(settings, client).run_tests(workspace, "pytest")
    assert _run_call(client)[0] == "issue-solver-sandbox:latest"


def test_an_allowed_image_is_used_for_tests(settings: Settings, workspace: Path) -> None:
    client = _client()
    _runner(settings, client).run_tests(workspace, "npm test", image=NODE)
    image, command, _ = _run_call(client)
    assert image == NODE
    assert command == ["npm", "test"]


@pytest.mark.parametrize(
    "image",
    ["evil/miner:latest", "node:21", "ubuntu", "node:20-slim "],
)
def test_an_image_that_is_not_allowed_is_refused_before_docker_is_asked(
    settings: Settings, workspace: Path, image: str
) -> None:
    client = _client()
    with pytest.raises(SandboxError, match="not allowed|not valid"):
        _runner(settings, client).run_tests(workspace, "pytest", image=image)
    client.images.get.assert_not_called()
    client.containers.run.assert_not_called()


@pytest.mark.parametrize("image", ["", "UPPER:case", "--privileged", "a b", "x" * 300, "a;b"])
def test_a_malformed_image_name_is_refused(settings: Settings, image: str) -> None:
    with pytest.raises(SandboxError, match="not valid"):
        validate_image(image, settings)


def test_a_missing_extra_image_is_never_pulled_and_the_message_says_how(
    settings: Settings, workspace: Path
) -> None:
    client = _client()
    client.images.get.side_effect = ImageNotFound("nope")
    with pytest.raises(SandboxError, match=r"docker pull node:20-slim"):
        _runner(settings, client).run_tests(workspace, "npm test", image=NODE)
    client.images.pull.assert_not_called()
    client.containers.run.assert_not_called()


def test_a_missing_builtin_image_still_says_to_build_it(
    settings: Settings, workspace: Path
) -> None:
    client = _client()
    client.images.get.side_effect = ImageNotFound("nope")
    with pytest.raises(SandboxError, match=r"docker build"):
        _runner(settings, client).run_tests(workspace, "pytest")


def test_a_custom_image_does_not_loosen_the_test_container(
    settings: Settings, workspace: Path
) -> None:
    client = _client()
    _runner(settings, client).run_tests(workspace, "npm test", image=NODE)
    options = _run_call(client)[2]
    assert options["network_mode"] == "none"
    assert options["volumes"][str(workspace.resolve())]["mode"] == "ro"
    assert options["user"] == SANDBOX_USER
    assert options["read_only"] is True
    assert options["cap_drop"] == ["ALL"]


# --- the install container -------------------------------------------------------------------


def test_the_install_phase_is_refused_unless_an_operator_enabled_it(
    tmp_path: Path, workspace: Path
) -> None:
    settings = make_settings(tmp_path, sandbox_setup_enabled=False)
    client = _client()
    with pytest.raises(SandboxError, match="SANDBOX_SETUP_ENABLED"):
        _runner(settings, client).run_setup(workspace, "npm ci")
    client.containers.run.assert_not_called()


def test_the_install_container_is_the_only_one_with_network(
    settings: Settings, workspace: Path
) -> None:
    client = _client()
    _runner(settings, client).run_setup(workspace, "npm ci", image=NODE)
    options = _run_call(client)[2]
    assert options["network_mode"] == "bridge"


def test_the_install_container_keeps_every_other_hardening_flag(
    settings: Settings, workspace: Path
) -> None:
    client = _client()
    _runner(settings, client).run_setup(workspace, "npm ci")
    options = _run_call(client)[2]
    assert options["read_only"] is True
    assert options["cap_drop"] == ["ALL"]
    assert options["security_opt"] == ["no-new-privileges:true"]
    assert options["privileged"] is False
    assert options["detach"] is True
    assert options["mem_limit"] == "768m"
    assert options["memswap_limit"] == "768m"
    assert options["pids_limit"] == SETUP_PIDS_LIMIT
    assert options["nano_cpus"] == 500_000_000
    assert options["working_dir"] == "/workspace"


def test_the_install_may_write_to_the_workspace_but_not_to_git(
    settings: Settings, workspace: Path
) -> None:
    client = _client()
    _runner(settings, client).run_setup(workspace, "npm ci")
    options = _run_call(client)[2]
    assert options["volumes"] == {str(workspace.resolve()): {"bind": "/workspace", "mode": "rw"}}
    # An empty tmpfs over .git: the install cannot read or change the repository's real git data.
    assert GIT_DIRECTORY == "/workspace/.git"
    assert GIT_DIRECTORY in options["tmpfs"]
    assert "noexec" in options["tmpfs"][GIT_DIRECTORY]


def test_the_install_gets_a_bigger_tmp_but_it_stays_non_executable(
    settings: Settings, workspace: Path
) -> None:
    client = _client()
    _runner(settings, client).run_setup(workspace, "npm ci")
    tmp = _run_call(client)[2]["tmpfs"]["/tmp"]
    assert "size=512M" in tmp and "noexec" in tmp and "nosuid" in tmp and "nodev" in tmp


def test_no_secrets_reach_the_install_container(
    settings: Settings, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_hostsecret")
    monkeypatch.setenv("GEMINI_API_KEY", "hostkey")
    client = _client()
    _runner(settings, client).run_setup(workspace, "npm ci")
    options = _run_call(client)[2]
    assert options["environment"] == CONTAINER_ENV
    assert "ghp_hostsecret" not in repr(options)
    assert "hostkey" not in repr(options)


def test_home_is_writable_for_any_image(settings: Settings, workspace: Path) -> None:
    client = _client()
    _runner(settings, client).run_setup(workspace, "npm ci")
    assert _run_call(client)[2]["environment"]["HOME"] == "/tmp"


def test_the_setup_command_is_an_argument_list_not_a_shell_string(
    settings: Settings, workspace: Path
) -> None:
    client = _client()
    _runner(settings, client).run_setup(workspace, "pip install --target .deps -r requirements.txt")
    _, command, _ = _run_call(client)
    assert command == ["pip", "install", "--target", ".deps", "-r", "requirements.txt"]


def test_a_shell_is_possible_only_when_asked_for_inside_the_container(
    settings: Settings, workspace: Path
) -> None:
    client = _client()
    _runner(settings, client).run_setup(workspace, 'sh -c "npm ci && npm run build"')
    assert _run_call(client)[1] == ["sh", "-c", "npm ci && npm run build"]


def test_the_install_uses_its_own_longer_timeout(settings: Settings, workspace: Path) -> None:
    container = _container()
    client = _client(container)
    _runner(settings, client).run_setup(workspace, "npm ci")
    container.wait.assert_called_once_with(timeout=240)


def test_an_explicit_install_timeout_overrides_the_setting(
    settings: Settings, workspace: Path
) -> None:
    container = _container()
    _runner(settings, _client(container)).run_setup(workspace, "npm ci", timeout_seconds=15)
    container.wait.assert_called_once_with(timeout=15)


def test_a_chosen_image_is_used_for_the_install(settings: Settings, workspace: Path) -> None:
    client = _client()
    _runner(settings, client).run_setup(workspace, "npm ci", image=NODE)
    assert _run_call(client)[0] == NODE
    client.images.get.assert_called_once_with(NODE)


def test_a_disallowed_image_is_refused_for_the_install_too(
    settings: Settings, workspace: Path
) -> None:
    client = _client()
    with pytest.raises(SandboxError, match="not allowed"):
        _runner(settings, client).run_setup(workspace, "npm ci", image="evil/image")
    client.containers.run.assert_not_called()


def test_a_successful_install_reports_success_and_the_container_is_removed(
    settings: Settings, workspace: Path
) -> None:
    container = _container(0, b"added 3 packages in 2s")
    result = _runner(settings, _client(container)).run_setup(workspace, "npm ci")
    assert result.passed is True
    assert "added 3 packages" in result.output
    container.remove.assert_called_once_with(force=True)


def test_a_failed_install_reports_the_exit_code_and_output(
    settings: Settings, workspace: Path
) -> None:
    container = _container(1, b"npm ERR! 404 Not Found - lodahs")
    result = _runner(settings, _client(container)).run_setup(workspace, "npm ci")
    assert result.passed is False
    assert result.exit_code == 1
    assert "404 Not Found" in result.output
    container.remove.assert_called_once_with(force=True)


def test_an_install_timeout_is_labelled_as_a_setup_timeout(
    settings: Settings, workspace: Path
) -> None:
    import requests

    container = _container()
    container.wait.side_effect = [requests.exceptions.ReadTimeout(), {"StatusCode": 137}]
    container.status = "running"
    result = _runner(settings, _client(container)).run_setup(workspace, "npm ci")
    assert result.timed_out is True
    assert result.passed is False
    assert result.summary.startswith("Setup run timed out after 240s")
    container.kill.assert_called_once()
    container.remove.assert_called_once_with(force=True)


def test_an_install_out_of_memory_is_labelled_as_a_setup_problem(
    settings: Settings, workspace: Path
) -> None:
    container = _container(137)
    container.attrs = {"State": {"OOMKilled": True, "ExitCode": 137}}
    result = _runner(settings, _client(container)).run_setup(workspace, "npm ci")
    assert result.oom_killed is True
    assert "Setup run was killed for exceeding the memory limit" in result.summary


def test_a_test_timeout_message_is_unchanged(settings: Settings, workspace: Path) -> None:
    import requests

    container = _container()
    container.wait.side_effect = [requests.exceptions.ReadTimeout(), {"StatusCode": 137}]
    container.status = "running"
    result = _runner(settings, _client(container)).run_tests(workspace, "pytest")
    assert result.summary.startswith("Test run timed out after 30s")


@pytest.mark.parametrize("command", ["", "   ", "a" * 257, "echo 'unclosed", "ok\x00bad"])
def test_a_bad_setup_command_is_rejected_before_docker_is_asked(
    settings: Settings, workspace: Path, command: str
) -> None:
    client = _client()
    with pytest.raises(SandboxError, match="Setup command"):
        _runner(settings, client).run_setup(workspace, command)
    client.containers.run.assert_not_called()


def test_the_install_may_only_mount_a_run_directory(settings: Settings, tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    client = _client()
    with pytest.raises(SandboxError, match="inside the workspace root"):
        _runner(settings, client).run_setup(outside, "npm ci")
    client.containers.run.assert_not_called()


# --- which user the install runs as ----------------------------------------------------------


def test_on_linux_the_install_runs_as_the_host_user_so_files_can_be_cleaned_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(os, "getgid", lambda: 1001, raising=False)
    assert runner_module._setup_user() == "1000:1001"


def test_a_root_host_user_never_makes_the_install_run_as_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(os, "getuid", lambda: 0, raising=False)
    monkeypatch.setattr(os, "getgid", lambda: 0, raising=False)
    assert runner_module._setup_user() == SANDBOX_USER


def test_without_posix_user_ids_the_install_uses_the_fixed_sandbox_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(os, "getuid", raising=False)
    assert runner_module._setup_user() == SANDBOX_USER


def test_the_install_container_is_started_as_that_user(
    settings: Settings, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "getuid", lambda: 4242, raising=False)
    monkeypatch.setattr(os, "getgid", lambda: 4243, raising=False)
    client = _client()
    _runner(settings, client).run_setup(workspace, "npm ci")
    assert _run_call(client)[2]["user"] == "4242:4243"


def test_the_test_container_is_always_the_fixed_sandbox_user(
    settings: Settings, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "getuid", lambda: 4242, raising=False)
    monkeypatch.setattr(os, "getgid", lambda: 4243, raising=False)
    client = _client()
    _runner(settings, client).run_tests(workspace, "pytest")
    assert _run_call(client)[2]["user"] == SANDBOX_USER


# --- split_command ---------------------------------------------------------------------------


def test_split_command_names_the_kind_of_command_in_errors() -> None:
    with pytest.raises(SandboxError, match="Setup command must not be empty"):
        split_command("  ", "Setup command")
    with pytest.raises(SandboxError, match="Test command could not be parsed"):
        split_command("echo 'x", "Test command")
