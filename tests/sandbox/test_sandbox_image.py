"""Builds the real sandbox image and checks it behaves as SECURITY.md requires.

Requires a running Docker daemon, so it is excluded from normal runs:
    pytest -m docker tests/sandbox/test_sandbox_image.py
"""

import subprocess
from collections.abc import Iterator
from pathlib import Path

import docker
import pytest
from docker.models.containers import Container

pytestmark = pytest.mark.docker

CONTEXT = Path(__file__).resolve().parents[2] / "docker" / "sandbox"
TAG = "issue-solver-sandbox:test"

# Same hardening the runner applies in TASK-010; the image must work under all of it.
HARDENING: dict[str, object] = {
    "read_only": True,
    "tmpfs": {"/tmp": "size=64M,noexec,nosuid,nodev"},
    "cap_drop": ["ALL"],
    "security_opt": ["no-new-privileges:true"],
    "network_mode": "none",
    "mem_limit": "512m",
    "pids_limit": 64,
}


@pytest.fixture(scope="module")
def client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def image(client: docker.DockerClient) -> Iterator[str]:
    client.images.build(path=str(CONTEXT), tag=TAG, rm=True)
    yield TAG
    client.images.remove(TAG, force=True)


def _run(client: docker.DockerClient, image: str, command: list[str], **kwargs: object) -> str:
    """Run a command in a hardened, always-removed container and return its output."""
    options = {**HARDENING, **kwargs}
    container: Container = client.containers.create(image, command, **options)  # type: ignore[arg-type]
    try:
        container.start()
        result = container.wait(timeout=60)
        output = container.logs().decode("utf-8", errors="replace").strip()
        assert result["StatusCode"] == 0, output
        return output
    finally:
        container.remove(force=True)


def test_whoami_is_sandboxuser(client: docker.DockerClient, image: str) -> None:
    assert _run(client, image, ["whoami"]) == "sandboxuser"


def test_runs_as_uid_and_gid_10001(client: docker.DockerClient, image: str) -> None:
    assert _run(client, image, ["id", "-u"]) == "10001"
    assert _run(client, image, ["id", "-g"]) == "10001"


def test_image_config_user_is_numeric_non_root(client: docker.DockerClient, image: str) -> None:
    config = client.images.get(image).attrs["Config"]

    assert config["User"] == "10001:10001"
    assert config["WorkingDir"] == "/workspace"


def test_git_and_pytest_are_available(client: docker.DockerClient, image: str) -> None:
    assert _run(client, image, ["git", "--version"]).startswith("git version")
    assert _run(client, image, ["pytest", "--version"]).startswith("pytest")
    assert _run(client, image, ["python", "--version"]).startswith("Python 3.12")


def test_workspace_exists_and_is_empty(client: docker.DockerClient, image: str) -> None:
    assert _run(client, image, ["sh", "-c", "pwd; ls -A /workspace | wc -l"]) == "/workspace\n0"


def test_root_filesystem_is_read_only_but_tmp_is_writable(
    client: docker.DockerClient, image: str
) -> None:
    script = (
        "touch /usr/should_fail 2>/dev/null && echo writable || echo readonly; "
        "touch /tmp/ok && echo tmp-ok"
    )
    assert _run(client, image, ["sh", "-c", script]) == "readonly\ntmp-ok"


def test_pytest_runs_a_mounted_workspace_under_full_hardening(
    client: docker.DockerClient, image: str, tmp_path: Path
) -> None:
    (tmp_path / "test_sample.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n")
    tmp_path.chmod(0o777)  # the container user (10001) must be able to read the mount

    output = _run(
        client,
        image,
        ["pytest", "-q", "-p", "no:cacheprovider"],
        volumes={str(tmp_path): {"bind": "/workspace", "mode": "ro"}},
    )

    assert "1 passed" in output


def test_git_trusts_the_mounted_workspace_despite_foreign_owner(
    client: docker.DockerClient, image: str, tmp_path: Path
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, capture_output=True)
    tmp_path.chmod(0o777)

    output = _run(
        client,
        image,
        ["git", "rev-parse", "--is-inside-work-tree"],
        volumes={str(tmp_path): {"bind": "/workspace", "mode": "ro"}},
    )

    assert output == "true"  # would fail with "dubious ownership" without safe.directory


def test_no_network_inside_container(client: docker.DockerClient, image: str) -> None:
    script = (
        "python -c \"import socket; socket.create_connection(('1.1.1.1', 53), 3)\" 2>&1 | tail -1"
    )
    output = _run(client, image, ["sh", "-c", script])

    assert "OSError" in output or "unreachable" in output.lower() or "Errno" in output


def test_no_secrets_baked_into_the_image(client: docker.DockerClient, image: str) -> None:
    attrs = client.images.get(image).attrs
    env = " ".join(attrs["Config"]["Env"]).lower()

    for word in ("token", "api_key", "secret", "password"):
        assert word not in env
