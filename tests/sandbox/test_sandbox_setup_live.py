"""Live checks of the install phase against a real Docker daemon (TASK-017).

Requires Docker running and the image built:
    docker build -t issue-solver-sandbox:latest docker/sandbox
    pytest -m docker tests/sandbox/test_sandbox_setup_live.py

No internet is needed: network *access* is checked by looking at the container's interfaces.
"""

import os
from pathlib import Path

import pytest

from issue_solver.core.config import Settings
from issue_solver.sandbox.runner import DockerSandboxRunner

pytestmark = pytest.mark.docker

# Present wherever the sandbox image was built, since our image is based on it.
OTHER_IMAGE = "python:3.12-slim"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        workspace_root=tmp_path / "workspaces",
        sandbox_timeout_seconds=60,
        sandbox_setup_enabled=True,
        sandbox_setup_timeout_seconds=60,
        allowed_sandbox_images=OTHER_IMAGE,
    )


@pytest.fixture
def runner(settings: Settings) -> DockerSandboxRunner:
    return DockerSandboxRunner(settings)


@pytest.fixture
def workspace(settings: Settings) -> Path:
    path = settings.workspace_root / "run-1"
    (path / ".git").mkdir(parents=True)
    (path / ".git" / "config").write_text("[remote]\n", encoding="utf-8")
    (path / "app.py").write_text("print('hi')\n", encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o755)
    return path


def test_the_install_has_a_network_interface_and_the_tests_do_not(
    runner: DockerSandboxRunner, workspace: Path
) -> None:
    setup = runner.run_setup(workspace, 'sh -c "ls /sys/class/net"')
    tests = runner.run_tests(workspace, 'sh -c "ls /sys/class/net"')

    assert setup.passed and tests.passed
    assert "eth0" in setup.output.split()
    assert tests.output.split() == ["lo"]


def test_what_the_install_writes_is_readable_by_the_tests_which_cannot_write_it(
    runner: DockerSandboxRunner, workspace: Path
) -> None:
    command = 'sh -c "mkdir -p deps && echo VALUE=42 > deps/config.txt"'
    assert runner.run_setup(workspace, command).passed

    read = runner.run_tests(workspace, "cat deps/config.txt")
    write = runner.run_tests(workspace, 'sh -c "echo x > deps/new.txt"')

    assert read.passed and "VALUE=42" in read.output
    assert not write.passed  # the test container sees the workspace read-only
    assert not (workspace / "deps" / "new.txt").exists()


def test_the_install_cannot_see_or_change_the_real_git_directory(
    runner: DockerSandboxRunner, workspace: Path
) -> None:
    listing = runner.run_setup(workspace, 'sh -c "ls -A .git | wc -l"')
    planted = runner.run_setup(workspace, 'sh -c "mkdir -p .git/hooks && echo evil > .git/hooks/x"')

    assert listing.passed and listing.output.strip() == "0"  # an empty tmpfs hides the clone's .git
    assert planted.passed
    assert (workspace / ".git" / "config").read_text(encoding="utf-8") == "[remote]\n"
    assert not (workspace / ".git" / "hooks").exists()


def test_the_install_keeps_the_other_restrictions(
    runner: DockerSandboxRunner, workspace: Path
) -> None:
    root_fs = runner.run_setup(workspace, 'sh -c "touch /etc/planted"')
    user = runner.run_setup(workspace, "id -u")
    caps = runner.run_setup(workspace, 'sh -c "grep CapEff /proc/self/status"')

    assert not root_fs.passed  # read-only root file system
    assert user.passed and user.output.strip() != "0"  # never root
    assert caps.passed and caps.output.split()[-1] == "0000000000000000"  # no capabilities


def test_no_host_secret_reaches_the_install_container(
    runner: DockerSandboxRunner, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_live_host_secret")
    monkeypatch.setenv("GEMINI_API_KEY", "live_host_key")

    result = runner.run_setup(workspace, "env")

    assert result.passed
    assert "ghp_live_host_secret" not in result.output
    assert "live_host_key" not in result.output
    assert "HOME=/tmp" in result.output


def test_a_failing_install_reports_its_exit_code_and_output(
    runner: DockerSandboxRunner, workspace: Path
) -> None:
    result = runner.run_setup(workspace, 'sh -c "echo broken >&2; exit 3"')

    assert result.passed is False
    assert result.exit_code == 3
    assert "broken" in result.output


def test_a_slow_install_is_killed_at_its_timeout(
    runner: DockerSandboxRunner, workspace: Path
) -> None:
    result = runner.run_setup(workspace, "sleep 30", timeout_seconds=3)

    assert result.timed_out is True
    assert result.passed is False
    assert result.summary.startswith("Setup run timed out after 3s")


def test_an_allowed_image_is_used_for_the_install_and_the_tests(
    runner: DockerSandboxRunner, workspace: Path
) -> None:
    setup = runner.run_setup(workspace, "python --version", image=OTHER_IMAGE)
    tests = runner.run_tests(workspace, "python --version", image=OTHER_IMAGE)

    assert setup.passed and setup.output.startswith("Python 3.12")
    assert tests.passed and tests.output.startswith("Python 3.12")
