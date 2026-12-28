"""``SANDBOX_RUNTIME``: run the test containers under another Docker runtime (TASK-023).

The point is gVisor (``runsc``) or Kata: a container then talks to a user-space or virtualised
kernel rather than the host's, so getting out of it takes a second flaw. Unset, nothing changes.
"""

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from issue_solver.core.config import Settings
from issue_solver.sandbox.runner import DockerSandboxRunner


def run(tmp_path: Path, method: str = "run_tests", **overrides: Any) -> dict[str, Any]:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, workspace_root=tmp_path / "ws", sandbox_setup_enabled=True, **overrides
    )
    run_dir = settings.workspace_root / "run-1"
    run_dir.mkdir(parents=True)
    container = MagicMock()
    container.wait.return_value = {"StatusCode": 0}
    container.logs.return_value = iter([b"1 passed in 0.1s"])
    container.status = "exited"
    container.attrs = {"State": {"OOMKilled": False, "ExitCode": 0}}
    client = MagicMock()
    client.containers.run.return_value = container
    runner = DockerSandboxRunner(settings, client=client)
    if method == "run_tests":
        runner.run_tests(run_dir, "pytest -q")
    else:
        runner.run_setup(run_dir, "pip install -r requirements.txt")
    _, kwargs = client.containers.run.call_args
    options: dict[str, Any] = kwargs
    return options


def test_nothing_is_passed_when_no_runtime_is_chosen(tmp_path: Path) -> None:
    assert "runtime" not in run(tmp_path)


def test_the_chosen_runtime_is_used_for_the_tests(tmp_path: Path) -> None:
    assert run(tmp_path, sandbox_runtime="runsc")["runtime"] == "runsc"


def test_and_for_the_install_phase(tmp_path: Path) -> None:
    assert run(tmp_path, method="run_setup", sandbox_runtime="runsc")["runtime"] == "runsc"


def test_choosing_a_runtime_does_not_loosen_any_other_control(tmp_path: Path) -> None:
    plain = run(tmp_path / "a")
    hardened = run(tmp_path / "b", sandbox_runtime="runsc")
    differing = {
        key for key in plain.keys() | hardened.keys() if plain.get(key) != hardened.get(key)
    }
    # Only the runtime itself differs (and the mounted folder, which sits under another tmp dir).
    assert differing <= {"runtime", "volumes"}
    for control in ("read_only", "cap_drop", "security_opt", "network_mode", "privileged", "user"):
        assert plain[control] == hardened[control]


def test_a_blank_setting_means_docker_default(tmp_path: Path) -> None:
    assert "runtime" not in run(tmp_path, sandbox_runtime="")
