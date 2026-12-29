"""Runs a repository's tests inside a hardened, ephemeral Docker container.

The code under test is untrusted, so it never runs on the host. Every container gets the
controls from SECURITY.md (non-root user, read-only root filesystem, no capabilities, no
privilege escalation, no network, memory/CPU/pid limits, a timeout) and is always removed.
"""

import logging
import os
import re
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

# Install phase (TASK-017): the only container that gets network access.
SETUP_TMPFS_OPTIONS = "size=512M,noexec,nosuid,nodev"  # package managers cache under /tmp
SETUP_PIDS_LIMIT = 256  # npm and pip spawn many short-lived processes
GIT_DIRECTORY = f"{CONTAINER_WORKDIR}/.git"
GIT_MASK_OPTIONS = "size=1M,noexec,nosuid,nodev"
IMAGE_NAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9._/:@-]{0,199}")

# The only environment the container receives. Never add host variables or secrets here.
CONTAINER_ENV = {
    "PYTEST_ADDOPTS": "-p no:cacheprovider",  # the workspace is read-only
    "PYTHONDONTWRITEBYTECODE": "1",
    # The user has no home directory, and images other than ours point HOME somewhere that does
    # not exist or is not writable. /tmp is the writable tmpfs.
    "HOME": "/tmp",
}


def split_command(command: str, label: str) -> list[str]:
    """Split a command into argv. The container runs it directly, with no shell involved.

    A shell is still reachable on purpose (``sh -c "a && b"``), but only inside the container.
    """
    if not isinstance(command, str) or not command.strip():
        raise SandboxError(f"{label} must not be empty")
    if len(command) > MAX_COMMAND_CHARS or "\x00" in command:
        raise SandboxError(f"{label} is too long or contains invalid characters")
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        raise SandboxError(f"{label} could not be parsed: {exc}") from exc
    if not argv or not argv[0]:
        raise SandboxError(f"{label} must not be empty")
    return argv


def validate_image(image: str | None, settings: Settings) -> str:
    """The image to use: the default, or one the operator listed in ``ALLOWED_SANDBOX_IMAGES``.

    Anyone who can call the API could otherwise make the host run any image, so the choice is
    limited to an allowlist. Images are never pulled automatically (see ``_ensure_image``).
    """
    chosen = settings.sandbox_image if image is None else image
    if not isinstance(chosen, str) or IMAGE_NAME_PATTERN.fullmatch(chosen) is None:
        raise SandboxError("Sandbox image name is not valid")
    if chosen not in settings.allowed_images:
        raise SandboxError(
            f"Sandbox image '{chosen}' is not allowed. Add it to ALLOWED_SANDBOX_IMAGES "
            "in .env (and docker pull it) to use it."
        )
    return chosen


def _setup_user() -> str:
    """The user the install container runs as.

    Files it creates (``node_modules``...) land in the host's workspace folder. On Linux a
    file owned by uid 10001 could not be deleted by the host user afterwards, so the install
    runs as the host's own (non-root) user there. Anywhere else, or when the host user is
    root, it uses the same fixed non-root user as the tests.
    """
    getuid = getattr(os, "getuid", None)
    getgid = getattr(os, "getgid", None)
    if getuid is None or getgid is None or getuid() == 0:
        return SANDBOX_USER
    return f"{getuid()}:{getgid()}"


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
        image: str | None = None,
    ) -> SandboxResult:
        """Run ``test_command`` against ``workspace_path`` in an isolated container.

        The tests never get network access and see the workspace read-only, whatever the image.
        """
        host_path = self._validate_workspace(workspace_path)
        command = self._parse_command(test_command)
        timeout = self._validate_timeout(timeout_seconds)
        chosen = validate_image(image, self._settings)
        self._ensure_image(chosen)
        return self._execute(chosen, command, self._container_options(host_path), timeout, "Test")

    def run_setup(
        self,
        workspace_path: str | Path,
        setup_command: str,
        timeout_seconds: int | None = None,
        image: str | None = None,
    ) -> SandboxResult:
        """Run ``setup_command`` (install dependencies) before the tests, with network access.

        This is the one container that can reach the network, so it is opt-in
        (``SANDBOX_SETUP_ENABLED``). Everything else about it is as strict as the test
        container, except that it may write to the workspace; see ``_setup_options``.
        """
        if not self._settings.sandbox_setup_enabled:
            raise SandboxError(
                "The dependency install phase is disabled. Set SANDBOX_SETUP_ENABLED=true "
                "in .env to allow it (see SECURITY.md)."
            )
        host_path = self._validate_workspace(workspace_path)
        command = split_command(setup_command, "Setup command")
        timeout = self._validate_timeout(
            self._settings.sandbox_setup_timeout_seconds
            if timeout_seconds is None
            else timeout_seconds
        )
        chosen = validate_image(image, self._settings)
        self._ensure_image(chosen)
        return self._execute(chosen, command, self._setup_options(host_path), timeout, "Setup")

    def _execute(
        self,
        image: str,
        command: list[str],
        options: dict[str, Any],
        timeout: int,
        label: str,
    ) -> SandboxResult:
        """Start one container, wait for it, collect its output, and always remove it."""
        container: Container | None = None
        started = time.monotonic()
        try:
            container = self._client.containers.run(image, command, **options)
            exit_code, timed_out = self._wait(container, timeout)
            oom_killed = self._was_oom_killed(container)
            raw_output = self._read_logs(container)
        except (DockerException, requests.RequestException) as exc:
            raise SandboxError(f"Sandbox execution failed: {exc}") from exc
        finally:
            if container is not None:
                self._remove(container)

        parsed = parse_test_output(raw_output)
        summary = self._with_reason(parsed.summary, timed_out, oom_killed, timeout, label)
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
            "Sandbox %s run finished: passed=%s exit_code=%s timed_out=%s oom_killed=%s",
            label.lower(),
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
        return split_command(test_command, "Test command")

    def _validate_timeout(self, timeout_seconds: int | None) -> int:
        timeout = (
            self._settings.sandbox_timeout_seconds if timeout_seconds is None else timeout_seconds
        )
        if not isinstance(timeout, int) or not 0 < timeout <= MAX_TIMEOUT_SECONDS:
            raise SandboxError(f"Timeout must be between 1 and {MAX_TIMEOUT_SECONDS} seconds")
        return timeout

    def _ensure_image(self, image: str) -> None:
        """Fail clearly if the image is missing, rather than letting Docker pull it."""
        try:
            self._client.images.get(image)
        except ImageNotFound as exc:
            if image == self._settings.sandbox_image:
                hint = f"Build it with: docker build -t {image} docker/sandbox"
            else:
                hint = f"Pull it with: docker pull {image}"
            raise SandboxError(f"Sandbox image '{image}' not found. {hint}") from exc
        except (DockerException, requests.RequestException) as exc:
            raise SandboxError(f"Cannot reach Docker. Is Docker Desktop running? ({exc})") from exc

    # -- container lifecycle ------------------------------------------------------------------

    def _mount_source(self, workspace: Path) -> str:
        """The folder as the Docker daemon must name it in a bind mount.

        The daemon resolves the source on *its* machine. When this process runs in a container,
        ``SANDBOX_HOST_WORKSPACE_ROOT`` says where the workspace root really is, and only the run's
        own folder name is taken from ``workspace``, which ``_validate_workspace`` has already
        checked to be a single directory directly under the root.
        """
        host_root = self._settings.sandbox_host_workspace_root
        if host_root is None:
            return str(workspace)
        separator = "\\" if "\\" in host_root else "/"
        return f"{host_root}{separator}{workspace.name}"

    def _container_options(self, host_path: Path) -> dict[str, Any]:
        """The hardening from SECURITY.md. Tests assert every one of these is passed."""
        settings = self._settings
        options: dict[str, Any] = {
            "detach": True,
            "user": SANDBOX_USER,
            "working_dir": CONTAINER_WORKDIR,
            "environment": dict(CONTAINER_ENV),
            "labels": dict(CONTAINER_LABEL),
            # Read-only: a test must not be able to plant files (e.g. in .git) that run on the host.
            "volumes": {self._mount_source(host_path): {"bind": CONTAINER_WORKDIR, "mode": "ro"}},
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
        if settings.sandbox_runtime:
            # e.g. gVisor ("runsc"): the container then talks to a user-space kernel instead of the
            # host's, so an escape from the container needs a second flaw in that kernel.
            options["runtime"] = settings.sandbox_runtime
        return options

    def _setup_options(self, host_path: Path) -> dict[str, Any]:
        """Options for the install container: the test options, minus what installing cannot do.

        Differences, each deliberate: network on (the point of the phase); the workspace is
        writable (dependencies are installed into it); ``.git`` is hidden behind an empty
        tmpfs so install code cannot plant hooks or config that git later runs on the host;
        more memory, processes and /tmp space, which package managers need. No secrets are
        passed, and every other flag stays as strict as for the tests.
        """
        settings = self._settings
        options = self._container_options(host_path)
        options.update(
            {
                "user": _setup_user(),
                "volumes": {
                    self._mount_source(host_path): {"bind": CONTAINER_WORKDIR, "mode": "rw"}
                },
                "tmpfs": {"/tmp": SETUP_TMPFS_OPTIONS, GIT_DIRECTORY: GIT_MASK_OPTIONS},
                "network_mode": "bridge",
                "mem_limit": settings.sandbox_setup_mem_limit,
                "memswap_limit": settings.sandbox_setup_mem_limit,
                "pids_limit": SETUP_PIDS_LIMIT,
            }
        )
        return options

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
    def _with_reason(
        summary: str, timed_out: bool, oom_killed: bool, timeout: int, label: str = "Test"
    ) -> str:
        reasons = []
        if timed_out:
            reasons.append(f"{label} run timed out after {timeout}s and was killed.")
        if oom_killed:
            reasons.append(f"{label} run was killed for exceeding the memory limit.")
        return "\n".join([*reasons, summary]).strip() if reasons else summary
