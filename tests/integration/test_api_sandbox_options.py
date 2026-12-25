"""``sandbox_image`` and ``setup_command`` on ``POST /api/v1/runs`` (TASK-017)."""

from pathlib import Path
from typing import Any

import pytest

from api_support import FIXED_LINE, make_settings
from node_support import content_based_sandbox, sandbox_result

NODE = "node:20-slim"
BUILTIN = "issue-solver-sandbox:latest"


class RecordingSandbox:
    """Test verdicts come from the real workspace; the install and the image are recorded."""

    def __init__(self, root: Path, install_result: Any = None) -> None:
        self.mock = content_based_sandbox(root, FIXED_LINE)
        verdict = self.mock.run_tests.side_effect
        self.setup_calls: list[tuple[str, str | None]] = []
        self.test_images: list[str | None] = []

        def run_setup(path: str, command: str, image: str | None = None, **_: Any) -> Any:
            self.setup_calls.append((command, image))
            return install_result or sandbox_result(True, output="installed")

        def run_tests(path: str, command: str, image: str | None = None, **_: Any) -> Any:
            self.test_images.append(image)
            return verdict(path, command)

        self.mock.run_setup.side_effect = run_setup
        self.mock.run_tests.side_effect = run_tests


@pytest.fixture
def enabled(tmp_path: Path) -> Any:
    return make_settings(tmp_path, sandbox_setup_enabled=True, allowed_sandbox_images=NODE)


# --- defaults and validation -----------------------------------------------------------------


def test_a_run_without_the_new_fields_behaves_as_before(make_api: Any) -> None:
    api = make_api()

    created = api.submit()

    detail = api.detail(created["run_id"])
    assert detail["sandbox_image"] is None
    assert detail["setup_command"] is None
    assert detail["status"] == "awaiting_approval"
    api.sandbox.run_setup.assert_not_called()


def test_a_setup_command_is_refused_while_the_install_phase_is_off(make_api: Any) -> None:
    api = make_api()

    response = api.client.post("/api/v1/runs", json=api.body(setup_command="npm ci"))

    assert response.status_code == 422
    assert "SANDBOX_SETUP_ENABLED" in response.json()["detail"]
    assert api.run_count() == 0  # refused at the door, not queued and failed later


def test_an_image_that_is_not_on_the_allowlist_is_refused(make_api: Any) -> None:
    api = make_api()

    response = api.client.post("/api/v1/runs", json=api.body(sandbox_image="evil/miner:latest"))

    assert response.status_code == 422
    assert "ALLOWED_SANDBOX_IMAGES" in response.json()["detail"]
    assert api.run_count() == 0


def test_the_builtin_image_may_always_be_named(make_api: Any) -> None:
    api = make_api()

    created = api.submit(sandbox_image=BUILTIN)

    assert api.detail(created["run_id"])["sandbox_image"] == BUILTIN


@pytest.mark.parametrize("image", ["UPPER:case", "has space", "--privileged", "a;b", "x" * 201, ""])
def test_a_malformed_image_name_is_a_validation_error(make_api: Any, image: str) -> None:
    api = make_api()

    response = api.client.post("/api/v1/runs", json=api.body(sandbox_image=image))

    assert response.status_code == 422
    assert api.run_count() == 0


@pytest.mark.parametrize("command", ["", "   ", "echo 'unclosed", "x" * 257])
def test_a_malformed_setup_command_is_a_validation_error(
    make_api: Any, enabled: Any, command: str
) -> None:
    api = make_api(settings=enabled)

    response = api.client.post("/api/v1/runs", json=api.body(setup_command=command))

    assert response.status_code == 422
    assert api.run_count() == 0


def test_the_new_fields_must_be_strings(make_api: Any, enabled: Any) -> None:
    api = make_api(settings=enabled)

    for body in (api.body(setup_command=["npm", "ci"]), api.body(sandbox_image=123)):
        assert api.client.post("/api/v1/runs", json=body).status_code == 422
    assert api.run_count() == 0


# --- a run with an install --------------------------------------------------------------------


def test_the_choices_are_stored_shown_and_used(make_api: Any, enabled: Any, tmp_path: Path) -> None:
    sandbox = RecordingSandbox(tmp_path / "ws")
    api = make_api(settings=enabled, sandbox=sandbox.mock)

    created = api.submit(sandbox_image=NODE, setup_command="npm ci", test_command="npm test")

    detail = api.detail(created["run_id"])
    assert detail["status"] == "awaiting_approval"
    assert detail["sandbox_image"] == NODE
    assert detail["setup_command"] == "npm ci"
    assert sandbox.setup_calls == [("npm ci", NODE)]
    assert sandbox.test_images == [NODE]
    assert any(e["node_name"] == "setup_sandbox" for e in api.events(created["run_id"]))


def test_an_install_without_a_new_image_uses_the_default_image(
    make_api: Any, enabled: Any, tmp_path: Path
) -> None:
    sandbox = RecordingSandbox(tmp_path / "ws")
    api = make_api(settings=enabled, sandbox=sandbox.mock)

    api.submit(setup_command="pip install --target .deps -r requirements.txt")

    assert sandbox.setup_calls == [("pip install --target .deps -r requirements.txt", None)]
    assert sandbox.test_images == [None]


def test_a_failed_install_is_visible_in_the_run_detail(
    make_api: Any, enabled: Any, tmp_path: Path
) -> None:
    failed = sandbox_result(False, exit_code=1, output="ERROR: No matching distribution")
    sandbox = RecordingSandbox(tmp_path / "ws", install_result=failed)
    api = make_api(settings=enabled, sandbox=sandbox.mock)

    created = api.submit(setup_command="pip install nothing")

    detail = api.detail(created["run_id"])
    assert detail["status"] == "failed"
    assert "dependency install failed (exit code 1)" in detail["error_message"]
    assert "No matching distribution" in detail["error_message"]
    assert "No matching distribution" in detail["test_output"]
    assert sandbox.test_images == []  # the tests never ran


def test_the_runs_choices_survive_an_approval(make_api: Any, enabled: Any, tmp_path: Path) -> None:
    sandbox = RecordingSandbox(tmp_path / "ws")
    api = make_api(settings=enabled, sandbox=sandbox.mock)
    created = api.submit(sandbox_image=NODE, setup_command="npm ci")

    response = api.approve(created["run_id"])

    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    detail = api.detail(created["run_id"])
    assert (detail["sandbox_image"], detail["setup_command"]) == (NODE, "npm ci")
    assert sandbox.setup_calls == [("npm ci", NODE)]  # approving did not install again
