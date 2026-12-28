"""Where the sandbox mounts a run's folder from when the API itself runs in a container (TASK-022).

The Docker daemon resolves a bind-mount source on the host. Inside the API container the path
``/workspaces/run-1`` means nothing to it, so ``SANDBOX_HOST_WORKSPACE_ROOT`` says where the
folder really is. Left unset, nothing changes.
"""

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from issue_solver.core.config import Settings
from issue_solver.core.exceptions import SandboxError
from issue_solver.sandbox.runner import CONTAINER_WORKDIR, DockerSandboxRunner


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {"workspace_root": tmp_path / "workspaces"}
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def run_and_get_mounts(settings: Settings, method: str = "run_tests") -> dict[str, Any]:
    run_dir = settings.workspace_root / "run-1"
    run_dir.mkdir(parents=True, exist_ok=True)
    client = MagicMock()
    container = MagicMock()
    container.wait.return_value = {"StatusCode": 0}
    container.logs.return_value = iter([b"1 passed in 0.1s"])
    container.status = "exited"
    container.attrs = {"State": {"OOMKilled": False, "ExitCode": 0}}
    client.containers.run.return_value = container
    runner = DockerSandboxRunner(settings, client=client)
    if method == "run_tests":
        runner.run_tests(run_dir, "pytest -q")
    else:
        runner.run_setup(run_dir, "pip install -r requirements.txt")
    _, kwargs = client.containers.run.call_args
    volumes: dict[str, Any] = kwargs["volumes"]
    return volumes


class TestMountSource:
    def test_without_the_setting_the_path_the_process_sees_is_mounted(self, tmp_path: Path) -> None:
        settings = make_settings(tmp_path)
        volumes = run_and_get_mounts(settings)
        assert list(volumes) == [str((settings.workspace_root / "run-1").resolve())]

    def test_a_linux_host_folder_replaces_the_root(self, tmp_path: Path) -> None:
        settings = make_settings(tmp_path, sandbox_host_workspace_root="/srv/issue-solver/work")
        volumes = run_and_get_mounts(settings)
        assert volumes == {
            "/srv/issue-solver/work/run-1": {"bind": CONTAINER_WORKDIR, "mode": "ro"}
        }

    def test_a_windows_host_folder_keeps_its_own_separator(self, tmp_path: Path) -> None:
        settings = make_settings(
            tmp_path, sandbox_host_workspace_root="C:\\Users\\Some One\\issue solver\\work"
        )
        volumes = run_and_get_mounts(settings)
        assert list(volumes) == ["C:\\Users\\Some One\\issue solver\\work\\run-1"]

    def test_a_windows_folder_written_with_slashes_stays_that_way(self, tmp_path: Path) -> None:
        settings = make_settings(tmp_path, sandbox_host_workspace_root="C:/work")
        assert list(run_and_get_mounts(settings)) == ["C:/work/run-1"]

    def test_the_install_phase_mounts_from_the_same_host_folder_but_writable(
        self, tmp_path: Path
    ) -> None:
        settings = make_settings(
            tmp_path, sandbox_host_workspace_root="/srv/work", sandbox_setup_enabled=True
        )
        volumes = run_and_get_mounts(settings, method="run_setup")
        assert volumes == {"/srv/work/run-1": {"bind": CONTAINER_WORKDIR, "mode": "rw"}}

    def test_a_trailing_slash_does_not_double_up(self, tmp_path: Path) -> None:
        settings = make_settings(tmp_path, sandbox_host_workspace_root="/srv/work/")
        assert list(run_and_get_mounts(settings)) == ["/srv/work/run-1"]

    def test_only_the_run_folder_is_ever_mounted_never_the_whole_root(self, tmp_path: Path) -> None:
        settings = make_settings(tmp_path, sandbox_host_workspace_root="/srv/work")
        (source,) = run_and_get_mounts(settings)
        assert source != "/srv/work"
        assert source.startswith("/srv/work/")

    def test_the_folder_must_still_be_a_single_run_directory_under_the_root(
        self, tmp_path: Path
    ) -> None:
        settings = make_settings(tmp_path, sandbox_host_workspace_root="/srv/work")
        nested = settings.workspace_root / "run-1" / "inner"
        nested.mkdir(parents=True)
        runner = DockerSandboxRunner(settings, client=MagicMock())
        with pytest.raises(SandboxError, match="single run directory"):
            runner.run_tests(nested, "pytest -q")


class TestSettingValidation:
    @pytest.mark.parametrize(
        ("given", "kept"),
        [
            ("/srv/work", "/srv/work"),
            ("/srv/work/", "/srv/work"),
            ("  /srv/work  ", "/srv/work"),
            ("C:\\work", "C:\\work"),
            ("D:/work/", "D:/work"),
            ("/path with spaces/work", "/path with spaces/work"),
        ],
    )
    def test_a_plain_absolute_folder_is_accepted(self, given: str, kept: str) -> None:
        assert (
            Settings(_env_file=None, sandbox_host_workspace_root=given).sandbox_host_workspace_root
            == kept
        )  # type: ignore[call-arg]

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_blank_means_not_set(self, blank: str) -> None:
        settings = Settings(_env_file=None, sandbox_host_workspace_root=blank)  # type: ignore[call-arg]
        assert settings.sandbox_host_workspace_root is None

    @pytest.mark.parametrize(
        "bad",
        [
            "work",
            "./work",
            "~/work",
            "../work",
            "/srv/../etc",
            "C:\\..\\Windows",
            "/",
            "C:\\",
            "C:",
            "/srv/work\n/etc",
            "/srv/work\x00",
        ],
    )
    def test_anything_but_a_plain_absolute_folder_is_refused(self, bad: str) -> None:
        with pytest.raises(ValidationError, match="SANDBOX_HOST_WORKSPACE_ROOT"):
            Settings(_env_file=None, sandbox_host_workspace_root=bad)  # type: ignore[call-arg]

    def test_it_defaults_to_unset(self) -> None:
        assert Settings(_env_file=None).sandbox_host_workspace_root is None  # type: ignore[call-arg]
