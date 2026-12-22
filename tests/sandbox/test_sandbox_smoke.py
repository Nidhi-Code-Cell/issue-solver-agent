"""Live checks of DockerSandboxRunner against a real Docker daemon.

Requires Docker running and the image built:
    docker build -t issue-solver-sandbox:latest docker/sandbox
    pytest -m docker tests/sandbox/test_sandbox_smoke.py

Test files here play the role of a hostile repository: they try to escape, hide secrets,
hang, exhaust memory and write to the host.
"""

import os
from pathlib import Path

import docker
import pytest

from issue_solver.core.config import Settings
from issue_solver.sandbox.runner import CONTAINER_LABEL, DockerSandboxRunner

pytestmark = pytest.mark.docker


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        workspace_root=tmp_path / "workspaces",
        sandbox_timeout_seconds=60,
    )


@pytest.fixture
def runner(settings: Settings) -> DockerSandboxRunner:
    return DockerSandboxRunner(settings)


def _make_workspace(settings: Settings, files: dict[str, str], name: str = "run-1") -> Path:
    path = settings.workspace_root / name
    path.mkdir(parents=True)
    for rel, content in files.items():
        (path / rel).write_text(content, encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o755)
        for item in path.iterdir():
            item.chmod(0o644)
    return path


def _sandbox_containers() -> list[object]:
    label = "=".join(next(iter(CONTAINER_LABEL.items())))
    return docker.from_env().containers.list(all=True, filters={"label": label})


def test_passing_tests_report_success(settings: Settings, runner: DockerSandboxRunner) -> None:
    workspace = _make_workspace(settings, {"test_ok.py": "def test_ok():\n    assert 2 + 2 == 4\n"})

    result = runner.run_tests(workspace, "pytest -q")

    assert result.passed is True
    assert result.exit_code == 0
    assert "1 passed" in result.output
    assert result.summary == ""


def test_failing_tests_report_failure_with_summary(
    settings: Settings, runner: DockerSandboxRunner
) -> None:
    workspace = _make_workspace(settings, {"test_bad.py": "def test_bad():\n    assert 1 == 2\n"})

    result = runner.run_tests(workspace, "pytest -q")

    assert result.passed is False
    assert result.exit_code == 1
    assert "FAILED test_bad.py::test_bad" in result.summary
    assert "1 failed" in result.output


def test_infinite_loop_is_killed_at_the_timeout(
    settings: Settings, runner: DockerSandboxRunner
) -> None:
    workspace = _make_workspace(
        settings, {"test_hang.py": "def test_hang():\n    while True:\n        pass\n"}
    )

    result = runner.run_tests(workspace, "pytest -q", timeout_seconds=5)

    assert result.timed_out is True
    assert result.passed is False
    assert result.duration_seconds < 40
    assert _sandbox_containers() == []


def test_memory_hog_is_killed_by_the_limit(settings: Settings) -> None:
    small = settings.model_copy(update={"sandbox_mem_limit": "64m"})
    workspace = _make_workspace(
        small, {"test_mem.py": "def test_mem():\n    x = bytearray(900 * 1024 * 1024)\n"}
    )

    result = DockerSandboxRunner(small).run_tests(workspace, "pytest -q")

    assert result.passed is False
    assert result.oom_killed is True
    assert _sandbox_containers() == []


def test_test_code_cannot_reach_the_network(
    settings: Settings, runner: DockerSandboxRunner
) -> None:
    code = (
        "import socket\n"
        "def test_net():\n"
        "    s = socket.socket()\n"
        "    s.settimeout(3)\n"
        "    s.connect(('1.1.1.1', 53))\n"
    )
    workspace = _make_workspace(settings, {"test_net.py": code})

    result = runner.run_tests(workspace, "pytest -q")

    assert result.passed is False
    assert "OSError" in result.output or "unreachable" in result.output.lower()


def test_test_code_cannot_write_to_the_mounted_workspace(
    settings: Settings, runner: DockerSandboxRunner
) -> None:
    code = "def test_write():\n    open('/workspace/planted.txt', 'w').write('pwned')\n"
    workspace = _make_workspace(settings, {"test_write.py": code})

    result = runner.run_tests(workspace, "pytest -q")

    assert result.passed is False
    assert not (workspace / "planted.txt").exists()
    assert not (workspace / ".pytest_cache").exists()


def test_root_filesystem_is_mounted_read_only(
    settings: Settings, runner: DockerSandboxRunner
) -> None:
    # A non-root user cannot write to /etc anyway, so check the mount flag itself.
    code = (
        "def test_root_ro():\n"
        "    mounts = [l.split() for l in open('/proc/mounts') if l.split()[1] == '/']\n"
        "    assert mounts, 'no root mount found'\n"
        "    assert 'ro' in mounts[-1][3].split(','), mounts[-1]\n"
    )
    workspace = _make_workspace(settings, {"test_root_ro.py": code})

    result = runner.run_tests(workspace, "pytest -q")

    assert result.passed is True, result.output


def test_tmp_is_writable_but_not_executable(
    settings: Settings, runner: DockerSandboxRunner
) -> None:
    code = (
        "import os, subprocess\n"
        "def test_tmp():\n"
        "    open('/tmp/ok.txt', 'w').write('fine')\n"
        "    open('/tmp/run.sh', 'w').write('#!/bin/sh\\necho hi\\n')\n"
        "    os.chmod('/tmp/run.sh', 0o755)\n"
        "    try:\n"
        "        subprocess.run(['/tmp/run.sh'], check=True)\n"
        "    except (PermissionError, OSError):\n"
        "        return\n"
        "    raise AssertionError('executed a file from noexec /tmp')\n"
    )
    workspace = _make_workspace(settings, {"test_tmp.py": code})

    result = runner.run_tests(workspace, "pytest -q")

    assert result.passed is True, result.output


def test_container_runs_unprivileged_with_no_capabilities(
    settings: Settings, runner: DockerSandboxRunner
) -> None:
    code = (
        "import os\n"
        "def test_identity():\n"
        "    assert os.getuid() == 10001 and os.getgid() == 10001\n"
        "    status = open('/proc/self/status').read()\n"
        "    caps = [l for l in status.splitlines() if l.startswith('CapBnd')][0]\n"
        "    assert caps.split()[1] == '0' * 16, caps\n"
        "    nnp = [l for l in status.splitlines() if l.startswith('NoNewPrivs')][0]\n"
        "    assert nnp.split()[1] == '1', nnp\n"
    )
    workspace = _make_workspace(settings, {"test_identity.py": code})

    result = runner.run_tests(workspace, "pytest -q")

    assert result.passed is True, result.output


def test_host_secrets_are_not_visible_inside(
    settings: Settings, runner: DockerSandboxRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_HOSTSECRET1234567890")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-HOSTSECRET")
    code = (
        "import os\n"
        "def test_env():\n"
        "    joined = ' '.join(f'{k}={v}' for k, v in os.environ.items())\n"
        "    assert 'HOSTSECRET' not in joined, joined\n"
        "    assert 'GITHUB_TOKEN' not in os.environ\n"
    )
    workspace = _make_workspace(settings, {"test_env.py": code})

    result = runner.run_tests(workspace, "pytest -q")

    assert result.passed is True, result.output


def test_fork_bomb_is_contained_by_the_pids_limit(settings: Settings) -> None:
    limited = settings.model_copy(update={"sandbox_pids_limit": 16})
    code = "import os\ndef test_fork():\n    for _ in range(200):\n        os.fork()\n"
    workspace = _make_workspace(limited, {"test_fork.py": code})

    result = DockerSandboxRunner(limited).run_tests(workspace, "pytest -q", timeout_seconds=30)

    assert result.passed is False
    assert _sandbox_containers() == []


def test_hostile_output_is_cleaned_and_redacted(
    settings: Settings, runner: DockerSandboxRunner
) -> None:
    code = (
        "def test_noise():\n"
        "    print('\\x1b[31mred\\x1b[0m \\x1b]0;evil title\\x07 ghp_abcdEFGH1234567890')\n"
        "    assert False\n"
    )
    workspace = _make_workspace(settings, {"test_noise.py": code})

    result = runner.run_tests(workspace, "pytest -q -s")

    assert "\x1b" not in result.output
    assert "ghp_abcdEFGH1234567890" not in result.output
    assert "red" in result.output


def test_huge_output_is_truncated(settings: Settings, runner: DockerSandboxRunner) -> None:
    code = (
        "def test_big():\n"
        "    for i in range(50000):\n"
        "        print('line', i, 'x' * 80)\n"
        "    assert False\n"
    )
    workspace = _make_workspace(settings, {"test_big.py": code})

    result = runner.run_tests(workspace, "pytest -q -s")

    assert len(result.output) < 12_000
    assert "characters truncated" in result.output


def test_no_containers_are_left_behind(settings: Settings, runner: DockerSandboxRunner) -> None:
    workspace = _make_workspace(settings, {"test_ok.py": "def test_ok():\n    pass\n"})

    runner.run_tests(workspace, "pytest -q")

    assert _sandbox_containers() == []
