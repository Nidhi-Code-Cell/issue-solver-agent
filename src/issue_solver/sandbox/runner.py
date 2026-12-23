"""Runs a repository's tests inside a hardened, ephemeral Docker container.

The code under test is untrusted, so it never runs on the host. Every container gets the
controls from SECURITY.md (non-root user, read-only root filesystem, no capabilities, no
privilege escalation, no network, memory/CPU/pid limits, a timeout) and is always removed.
"""

import logging
import shlex
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import docker
import requests
from docker.errors import APIError, DockerException, ImageNotFound, NotFound
from docker.models.containers import Container

from issue_solver.core.config import Settings
from issue_solver.core.exceptions import SandboxError
from issue_solver.sandbox.parser import parse_test_output

logger = logging.getLogger(__name__)

SANDBOX_USER = "10001:10001"
CONTAINER_WORKDIR = "/workspace"
TMPFS_OPTIONS = "size=64M,noexec,nosuid,nodev"
MAX_COMMAND_CHARS = 256  # matches solve_runs.test_command (String(256))
MAX_TIMEOUT_SECONDS = 3600
MAX_CAPTURE_BYTES = 1_000_000  # only the last ~1 MB of output is kept in memory
KILL_GRACE_SECONDS = 10
DOCKER_PING_TIMEOUT_SECONDS = 3
DOCKER_SLOW_PING_TIMEOUT_SECONDS = 10  # one retry when the daemon is reachable but slow
CONTAINER_LABEL = {"issue-solver.role": "sandbox"}

# The only environment the container receives. Never add host variables or secrets here.
CONTAINER_ENV = {
    "PYTEST_ADDOPTS": "-p no:cacheprovider",  # the workspace is read-only
    "PYTHONDONTWRITEBYTECODE": "1",
}


def _ping_docker(timeout: int) -> bool:
    client = docker.from_env(timeout=timeout)
    try:
        return bool(client.ping())
    finally:
        client.close()


def docker_is_available() -> bool:
    """True if a Docker daemon answers. Never raises.

    A missing daemon fails instantly and is reported at once. A *timeout* means the daemon
    accepted the connection but answered slowly (seen on Docker Desktop right after the app
    starts), so it gets one retry with a longer timeout before being called unavailable.
    """
    for timeout in (DOCKER_PING_TIMEOUT_SECONDS, DOCKER_SLOW_PING_TIMEOUT_SECONDS):
        try:
            return _ping_docker(timeout)
        except requests.exceptions.Timeout:
            logger.warning("Docker did not answer within %ss; trying again", timeout)
        except Exception as exc:
            # Say why: a bare 'unavailable' gives an operator nothing to act on.
            logger.warning("Docker is not available: %s: %s", type(exc).__name__, str(exc)[:200])
            return False
    logger.warning("Docker is not available: it did not answer in time")
    return False


@dataclass(frozen=True)
class SandboxResult:
    """Outcome of one sandboxed test run. ``passed`` means exit code 0 and no timeout."""

    passed: bool
    exit_code: int | None
    timed_out: bool
    oom_killed: bool
    output: str
    summary: str
    duration_seconds: float


class DockerSandboxRunner:
    """Executes test commands in throwaway containers built from ``Settings.sandbox_image``."""

    def __init__(
        self, settings: Settings | None = None, client: docker.DockerClient | None = None
    ) -> None:
        self._settings = settings or Settings()
        if client is not None:
            self._client = client
        else:
            try:
                self._client = docker.from_env()
            except DockerException as exc:
                raise SandboxError(f"Cannot create Docker client: {exc}") from exc

    # -- public API ---------------------------------------------------------------------------

    def run_tests(
        self,
        workspace_path: str | Path,
        test_command: str,
        timeout_seconds: int | None = None,
    ) -> SandboxResult:
        """Run ``test_command`` against ``workspace_path`` in an isolated container."""
        host_path = self._validate_workspace(workspace_path)
        command = self._parse_command(test_command)
        timeout = self._validate_timeout(timeout_seconds)
        self._ensure_image()

        container: Container | None = None
        started = time.monotonic()
        try:
            container = self._client.containers.run(
                self._settings.sandbox_image,
                command,
                **self._container_options(host_path),
            )
            exit_code, timed_out = self._wait(container, timeout)
            oom_killed = self._was_oom_killed(container)
            raw_output = self._read_logs(container)
        except (DockerException, requests.RequestException) as exc:
            raise SandboxError(f"Sandbox execution failed: {exc}") from exc
        finally:
            if container is not None:
                self._remove(container)

        parsed = parse_test_output(raw_output)
        summary = self._with_reason(parsed.summary, timed_out, oom_killed, timeout)
        result = SandboxResult(
            passed=exit_code == 0 and not timed_out,
            exit_code=exit_code,
            timed_out=timed_out,
            oom_killed=oom_killed,
            output=parsed.output,
            summary=summary,
            duration_seconds=round(time.monotonic() - started, 2),
        )
        logger.info(
            "Sandbox run finished: passed=%s exit_code=%s timed_out=%s oom_killed=%s",
            result.passed,
            result.exit_code,
            result.timed_out,
            result.oom_killed,
        )
        return result

    # -- validation ---------------------------------------------------------------------------

    def _validate_workspace(self, workspace_path: str | Path) -> Path:
        """Only a single run directory directly under the workspace root may be mounted."""
        root = Path(self._settings.workspace_root).resolve()
        candidate = Path(workspace_path)
        if candidate.is_symlink():
            raise SandboxError("Workspace path must not be a symbolic link")
        resolved = candidate.resolve()
        if not resolved.is_dir():
            raise SandboxError(f"Workspace directory does not exist: {workspace_path}")
        if resolved.parent != root:
            raise SandboxError("Workspace must be a single run directory inside the workspace root")
        return resolved

    @staticmethod
    def _parse_command(test_command: str) -> list[str]:
        """Split into argv. The container runs it directly, with no shell involved."""
        if not isinstance(test_command, str) or not test_command.strip():
            raise SandboxError("Test command must not be empty")
        if len(test_command) > MAX_COMMAND_CHARS or "\x00" in test_command:
            raise SandboxError("Test command is too long or contains invalid characters")
        try:
            argv = shlex.split(test_command)
        except ValueError as exc:
            raise SandboxError(f"Test command could not be parsed: {exc}") from exc
        if not argv or not argv[0]:
            raise SandboxError("Test command must not be empty")
        return argv

    def _validate_timeout(self, timeout_seconds: int | None) -> int:
        timeout = (
            self._settings.sandbox_timeout_seconds if timeout_seconds is None else timeout_seconds
        )
        if not isinstance(timeout, int) or not 0 < timeout <= MAX_TIMEOUT_SECONDS:
            raise SandboxError(f"Timeout must be between 1 and {MAX_TIMEOUT_SECONDS} seconds")
        return timeout

    def _ensure_image(self) -> None:
        """Fail clearly if the image is missing, rather than letting Docker pull it."""
        image = self._settings.sandbox_image
        try:
            self._client.images.get(image)
        except ImageNotFound as exc:
            raise SandboxError(
                f"Sandbox image '{image}' not found. Build it with: "
                f"docker build -t {image} docker/sandbox"
            ) from exc
        except (DockerException, requests.RequestException) as exc:
            raise SandboxError(f"Cannot reach Docker. Is Docker Desktop running? ({exc})") from exc

    # -- container lifecycle ------------------------------------------------------------------

    def _container_options(self, host_path: Path) -> dict[str, Any]:
        """The hardening from SECURITY.md. Tests assert every one of these is passed."""
        settings = self._settings
        return {
            "detach": True,
            "user": SANDBOX_USER,
            "working_dir": CONTAINER_WORKDIR,
            "environment": dict(CONTAINER_ENV),
            "labels": dict(CONTAINER_LABEL),
            # Read-only: a test must not be able to plant files (e.g. in .git) that run on the host.
            "volumes": {str(host_path): {"bind": CONTAINER_WORKDIR, "mode": "ro"}},
            "read_only": True,
            "tmpfs": {"/tmp": TMPFS_OPTIONS},
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "network_mode": "none",
            "privileged": False,
            "mem_limit": settings.sandbox_mem_limit,
            "memswap_limit": settings.sandbox_mem_limit,  # no swap beyond the memory limit
            "nano_cpus": settings.sandbox_cpu_nano,
            "pids_limit": settings.sandbox_pids_limit,
        }

    @staticmethod
    def _wait(container: Container, timeout: int) -> tuple[int | None, bool]:
        """Wait for exit. Returns ``(exit_code, timed_out)``; a timed-out container is killed."""
        try:
            result = container.wait(timeout=timeout)
            return int(result["StatusCode"]), False
        except (requests.exceptions.ReadTimeout, requests.exceptions.ConnectionError):
            # Depending on the platform a timeout surfaces as ReadTimeout or ConnectionError, and
            # a lost daemon looks the same. Ask Docker what actually happened.
            container.reload()
            if container.status != "running":
                return int(container.attrs["State"]["ExitCode"]), False

        try:
            container.kill()
        except APIError:
            logger.debug("Container already stopped when kill was attempted")
        try:
            container.wait(timeout=KILL_GRACE_SECONDS)
        except (requests.exceptions.RequestException, DockerException):
            logger.warning("Container did not report exit after kill; it will be force-removed")
        return None, True

    @staticmethod
    def _was_oom_killed(container: Container) -> bool:
        try:
            container.reload()
            return bool(container.attrs["State"].get("OOMKilled", False))
        except (DockerException, requests.RequestException, KeyError):
            return False

    @staticmethod
    def _read_logs(container: Container) -> bytes:
        """Read stdout+stderr, keeping only the last ``MAX_CAPTURE_BYTES`` in memory."""
        chunks: deque[bytes] = deque()
        size = 0
        # follow=False: return what exists now. With stream=True docker-py would otherwise follow
        # the log and block until the container exits, hanging the agent on a stuck container.
        for chunk in container.logs(stdout=True, stderr=True, stream=True, follow=False):
            chunks.append(chunk)
            size += len(chunk)
            while size - len(chunks[0]) >= MAX_CAPTURE_BYTES:
                size -= len(chunks.popleft())
        data = b"".join(chunks)
        return data[-MAX_CAPTURE_BYTES:]

    @staticmethod
    def _remove(container: Container) -> None:
        """Always force-remove the container; never let cleanup hide the real outcome."""
        try:
            container.remove(force=True)
        except NotFound:
            pass
        except (DockerException, requests.RequestException):
            logger.error("Failed to remove sandbox container %s", container.short_id, exc_info=True)

    @staticmethod
    def _with_reason(summary: str, timed_out: bool, oom_killed: bool, timeout: int) -> str:
        reasons = []
        if timed_out:
            reasons.append(f"Test run timed out after {timeout}s and was killed.")
        if oom_killed:
            reasons.append("Test run was killed for exceeding the memory limit.")
        return "\n".join([*reasons, summary]).strip() if reasons else summary
