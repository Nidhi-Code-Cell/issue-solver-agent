"""Local git workspace: safe clone, bounded file access, diff apply and diff export.

Everything here handles untrusted content (repository files and LLM-generated diffs), so:
* git is always invoked with an argument list (never through a shell),
* every path is resolved and must stay inside the run's workspace,
* nothing may read or write the ``.git`` directory through this API,
* repository code is never executed (tests run in the Docker sandbox, not here).
"""

import base64
import logging
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from issue_solver.core.config import Settings
from issue_solver.core.exceptions import GitHubClientError, PatchApplicationError
from issue_solver.core.logging import SecretRedactor
from issue_solver.github.client import parse_repo_url, validate_branch_name

logger = logging.getLogger(__name__)

_RUN_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
_SECRET_ENV_HINTS = ("TOKEN", "KEY", "SECRET", "PASSWORD")

CLONE_TIMEOUT_SECONDS = 300
GIT_TIMEOUT_SECONDS = 60
MAX_LISTED_FILES = 1000
MAX_READ_BYTES = 100_000
MAX_DIFF_BYTES = 1_000_000
PUSH_TIMEOUT_SECONDS = 120
MAX_COMMIT_MESSAGE_CHARS = 2_000
_AGENT_NAME = "Issue Solver Agent"
_AGENT_EMAIL = "issue-solver-agent@users.noreply.github.com"
# Build/test artifacts the sandbox may leave behind; never commit these.
_ARTIFACT_PATTERNS = (
    "__pycache__/",
    "*.py[cod]",
    ".pytest_cache/",
    ".mypy_cache/",
    ".ruff_cache/",
    ".coverage",
    "htmlcov/",
)
_ERROR_TEXT_LIMIT = 500
_GLOB_CHARACTERS = re.compile(r"([\\*?\[\]])")


def _exclude_pattern(path: str) -> str:
    """A ``.git/info/exclude`` line matching exactly ``path`` (relative to the repository root).

    File names are untrusted: without escaping, a name such as ``*`` or ``!keep`` would be read
    as a glob or a negation and hide (or fail to hide) other files.
    """
    if "\n" in path or "\r" in path:
        raise PatchApplicationError("The install created a file name that cannot be handled")
    escaped = _GLOB_CHARACTERS.sub(r"\\\1", path)
    if escaped.startswith(("#", "!")):
        escaped = "\\" + escaped
    stripped = escaped.rstrip(" ")
    escaped = stripped + "".join("\\ " for _ in range(len(escaped) - len(stripped)))
    return "/" + escaped


def _validate_run_id(run_id: str) -> str:
    """Run IDs become directory names (and are deleted on cleanup), so keep them tame."""
    if not isinstance(run_id, str) or _RUN_ID_PATTERN.fullmatch(run_id) is None:
        raise PatchApplicationError("Invalid run id")
    return run_id


def _git_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for git: no prompts and no credentials inherited from the host."""
    env = {
        name: value
        for name, value in os.environ.items()
        if not any(hint in name.upper() for hint in _SECRET_ENV_HINTS)
    }
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.update(extra or {})
    return env


def _short(data: bytes) -> str:
    return data.decode("utf-8", errors="replace").strip()[:_ERROR_TEXT_LIMIT]


def _strip_first_component(path: str) -> str:
    """Mimic ``git apply -p1``: drop the leading ``a/`` or ``b/`` of a diff header path."""
    return path.split("/", 1)[1] if "/" in path else path


def _diff_paths(diff_text: str) -> list[str]:
    """Collect every file path a unified diff would touch. Rejects unsupported constructs."""
    paths: list[str] = []

    def add(raw: str, strip_prefix: bool) -> None:
        raw = raw.split("\t", 1)[0].strip()
        if raw == "/dev/null":
            return
        if raw.startswith('"'):
            raise PatchApplicationError("Quoted paths in diffs are not supported")
        paths.append(_strip_first_component(raw) if strip_prefix else raw)

    for line in diff_text.splitlines():
        if line.startswith(("--- ", "+++ ")):
            add(line[4:], strip_prefix=True)
        elif line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            add(line.split(" ", 2)[2], strip_prefix=False)
        elif line.startswith("diff --git "):
            parts = line[len("diff --git ") :].split(" ")
            if len(parts) == 2:  # unambiguous only when paths contain no spaces
                add(parts[0], strip_prefix=True)
                add(parts[1], strip_prefix=True)
        elif line.startswith(("new file mode ", "new mode ")) and line.endswith("120000"):
            raise PatchApplicationError("Symbolic links in diffs are not allowed")
    return paths


def _token_header_env(token: str) -> dict[str, str]:
    """Git config (via env, not argv) that sends ``token`` as an HTTP Authorization header."""
    credentials = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {credentials}",
    }


def _on_rmtree_error(func: Callable[..., Any], path: str, _exc: object) -> None:
    """Git marks object files read-only; make them writable so Windows can delete them."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


class WorkspaceManager:
    """Manages one cloned repository per run under ``workspace_root/<run_id>``."""

    def __init__(self, workspace_root: Path | None = None) -> None:
        root = workspace_root if workspace_root is not None else Settings().workspace_root
        self._root = Path(root).resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._repo_path: Path | None = None

    # -- lifecycle ----------------------------------------------------------------------------

    @property
    def repo_path(self) -> Path:
        """Absolute path of the active workspace (mounted into the sandbox later)."""
        if self._repo_path is None:
            raise PatchApplicationError("No active workspace; call clone_repo or attach first")
        return self._repo_path

    def _path_for(self, run_id: str) -> Path:
        path = (self._root / _validate_run_id(run_id)).resolve()
        if path.parent != self._root:
            raise PatchApplicationError("Invalid run id")
        return path

    def attach(self, run_id: str) -> Path:
        """Re-open an existing workspace (e.g. after a restart or on graph resume)."""
        path = self._path_for(run_id)
        if not (path / ".git").is_dir():
            raise PatchApplicationError(f"No workspace found for run {run_id}")
        self._repo_path = path
        return path

    def clone_repo(self, repo_url: str, run_id: str, token: str | None = None) -> Path:
        """Shallow-clone a validated GitHub repository into the run's workspace.

        ``token`` is only needed for private repositories. It is sent for this one git process
        via its environment and is never written to the clone's config or the command line.
        """
        repo_ref = parse_repo_url(repo_url)  # rejects file://, ssh://, other hosts
        dest = self._path_for(run_id)
        if dest.exists():
            raise PatchApplicationError(f"Workspace already exists for run {run_id}")

        self._clone(repo_ref.clone_url, dest, _token_header_env(token) if token else None)
        self._repo_path = dest
        logger.info("Cloned %s into workspace for run %s", repo_ref.full_name, run_id)
        return dest

    def _clone(self, clone_url: str, dest: Path, auth_env: dict[str, str] | None = None) -> None:
        command = [
            "git",
            "clone",
            "--depth",
            "1",
            "--no-tags",
            "-c",
            "core.autocrlf=false",
            "--",
            clone_url,
            str(dest),
        ]
        try:
            result = subprocess.run(  # fixed argv + validated URL, no shell
                command,
                capture_output=True,
                timeout=CLONE_TIMEOUT_SECONDS,
                env=_git_env({"GIT_ALLOW_PROTOCOL": "https", **(auth_env or {})}),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            shutil.rmtree(dest, ignore_errors=True, onexc=_on_rmtree_error)
            raise GitHubClientError("git clone timed out") from exc
        if result.returncode != 0:
            shutil.rmtree(dest, ignore_errors=True, onexc=_on_rmtree_error)
            detail = SecretRedactor(auth_env.values() if auth_env else ()).redact(
                _short(result.stderr)
            )
            raise GitHubClientError(f"git clone failed: {detail}")

    def cleanup(self, run_id: str) -> None:
        """Delete the run's workspace. Safe to call when it does not exist."""
        path = self._path_for(run_id)
        if path.exists():
            shutil.rmtree(path, onexc=_on_rmtree_error)
        if self._repo_path == path:
            self._repo_path = None

    # -- safe file access ---------------------------------------------------------------------

    def _safe_path(self, rel_path: str) -> Path:
        """Resolve ``rel_path`` inside the workspace or raise ``PatchApplicationError``."""
        root = self.repo_path.resolve()
        if not isinstance(rel_path, str) or not rel_path or "\x00" in rel_path:
            raise PatchApplicationError("Invalid file path")
        if Path(rel_path).is_absolute() or rel_path.startswith(("/", "\\")):
            raise PatchApplicationError(f"Path escapes workspace: {rel_path!r}")

        candidate = (root / rel_path).resolve()  # also follows symlinks
        if not candidate.is_relative_to(root):
            raise PatchApplicationError(f"Path escapes workspace: {rel_path!r}")
        if any(part.lower() == ".git" for part in candidate.relative_to(root).parts):
            raise PatchApplicationError("Access to the .git directory is not allowed")
        return candidate

    def list_files(self, max_files: int = MAX_LISTED_FILES) -> list[str]:
        """List tracked and untracked (non-ignored) files, sorted, capped at ``max_files``."""
        result = self._git(["ls-files", "-z", "--cached", "--others", "--exclude-standard"])
        names = [n for n in result.stdout.decode("utf-8", errors="replace").split("\0") if n]
        return sorted(names)[:max_files]

    def read_file_safe(self, rel_path: str, max_bytes: int = MAX_READ_BYTES) -> str:
        """Read a text file inside the workspace, truncated to ``max_bytes``."""
        path = self._safe_path(rel_path)
        if not path.is_file():
            raise PatchApplicationError(f"File not found: {rel_path!r}")
        with path.open("rb") as handle:
            data = handle.read(max_bytes)
        return data.decode("utf-8", errors="replace")

    # -- patching -----------------------------------------------------------------------------

    def apply_unified_diff(self, diff_text: str) -> None:
        """Validate and apply a unified diff to the workspace (all-or-nothing)."""
        if not diff_text or not diff_text.strip():
            raise PatchApplicationError("Diff is empty")
        if len(diff_text.encode("utf-8")) > MAX_DIFF_BYTES:
            raise PatchApplicationError("Diff is too large")

        paths = _diff_paths(diff_text)
        if not paths:
            raise PatchApplicationError("Diff does not reference any file")
        for path in paths:
            self._safe_path(path)  # traversal, absolute paths, symlink escapes, .git

        payload = diff_text if diff_text.endswith("\n") else diff_text + "\n"
        for extra in (["--check"], []):  # dry run first so a bad patch changes nothing
            result = self._git(["apply", *extra, "-"], input_bytes=payload.encode("utf-8"))
            if result.returncode != 0:
                raise PatchApplicationError(f"Patch failed to apply: {_short(result.stderr)}")

    def reset_changes(self) -> None:
        """Discard every change (edits, new files, staged state) and return to a clean checkout.

        Needed before applying a replacement patch after failed tests. Only touches this run's
        workspace; ``.git`` itself and the checked-out commit are left alone.
        """
        self._git(["reset", "--hard", "HEAD"], check=True)
        self._git(["clean", "-fd"], check=True)

    def hide_install_artifacts(self) -> list[str]:
        """Keep what a dependency install created out of git, and undo what it changed.

        Run once after the install phase. Tracked files the install touched (a rewritten
        lockfile, say) are restored. Everything it *created* (``node_modules``, ``.deps``...)
        is added to ``.git/info/exclude``, a file that is local to this clone and never part of
        a commit. Excluded paths stay out of ``get_diff``, ``list_files``, ``git clean`` (so a
        retry does not delete the installed dependencies) and the pushed commit.

        Returns the hidden top-level paths (directories end with ``/``).
        """
        self._git(["reset", "--hard", "HEAD"], check=True)
        result = self._git(
            ["ls-files", "-z", "--others", "--exclude-standard", "--directory"], check=True
        )
        paths = [p for p in result.stdout.decode("utf-8", errors="replace").split("\0") if p]
        if not paths:
            return []
        patterns = [_exclude_pattern(path) for path in paths]
        exclude = self.repo_path / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        separator = "" if not existing or existing.endswith("\n") else "\n"
        exclude.write_text(existing + separator + "\n".join(patterns) + "\n", encoding="utf-8")
        return paths

    def get_diff(self) -> str:
        """Return the unified diff of all changes (including new files) against HEAD."""
        self._git(["add", "--intent-to-add", "--all"], check=True)
        result = self._git(["diff", "--no-color", "--no-ext-diff", "--no-textconv"], check=True)
        return result.stdout.decode("utf-8", errors="replace")

    # -- branch, commit, push ----------------------------------------------------------------

    def create_branch_and_push(
        self, branch_name: str, commit_message: str, token: str | None = None
    ) -> str:
        """Commit all changes on a new feature branch and push it. Returns the commit SHA.

        Only ``fix/issue-<n>-<run id prefix>`` branches are allowed, so ``main``/``master`` can
        never be pushed. The push is never forced. The token (if given) reaches git only
        through the push process environment, never through its arguments.
        """
        validate_branch_name(branch_name)
        message = commit_message.strip()
        if not message or len(message) > MAX_COMMIT_MESSAGE_CHARS:
            raise PatchApplicationError("Commit message is empty or too long")
        auth_env = self._push_auth_env(token)

        self._ignore_build_artifacts()
        self._git(["add", "--all"], check=True)
        if self._git(["diff", "--cached", "--quiet"]).returncode == 0:
            raise PatchApplicationError("No changes to commit")
        self._git(["checkout", "-b", branch_name], check=True)
        self._git(
            ["commit", "--no-verify", "--no-gpg-sign", "-m", message],
            check=True,
            extra_env={
                "GIT_AUTHOR_NAME": _AGENT_NAME,
                "GIT_AUTHOR_EMAIL": _AGENT_EMAIL,
                "GIT_COMMITTER_NAME": _AGENT_NAME,
                "GIT_COMMITTER_EMAIL": _AGENT_EMAIL,
            },
        )

        refspec = f"refs/heads/{branch_name}:refs/heads/{branch_name}"
        result = self._git(
            ["push", "--no-verify", "origin", refspec],
            extra_env=auth_env,
            timeout=PUSH_TIMEOUT_SECONDS,
        )
        if result.returncode != 0:
            secrets = [token, auth_env.get("GIT_CONFIG_VALUE_0", "")] if token else []
            detail = SecretRedactor([s for s in secrets if s]).redact(_short(result.stderr))
            raise GitHubClientError(f"git push failed: {detail}")

        sha = self._git(["rev-parse", "HEAD"], check=True).stdout.decode().strip()
        logger.info("Pushed branch %s (%s)", branch_name, sha[:8])
        return sha

    def _push_auth_env(self, token: str | None) -> dict[str, str]:
        """Build git config env that sends the token as an HTTP header, https GitHub only."""
        if not token:
            return {}
        origin = self._git(["remote", "get-url", "origin"], check=True).stdout.decode().strip()
        parse_repo_url(origin)  # refuse to send the token anywhere but https://github.com
        return _token_header_env(token)

    def _ignore_build_artifacts(self) -> None:
        """Locally (not in the repo) ignore sandbox leftovers such as ``__pycache__``."""
        exclude = self.repo_path / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        missing = [p for p in _ARTIFACT_PATTERNS if p not in existing.splitlines()]
        if missing:
            separator = "" if not existing or existing.endswith("\n") else "\n"
            exclude.write_text(existing + separator + "\n".join(missing) + "\n", encoding="utf-8")

    # -- git helper ---------------------------------------------------------------------------

    def _git(
        self,
        args: list[str],
        input_bytes: bytes | None = None,
        check: bool = False,
        extra_env: dict[str, str] | None = None,
        timeout: int = GIT_TIMEOUT_SECONDS,
    ) -> subprocess.CompletedProcess[bytes]:
        try:
            result = subprocess.run(  # fixed argv, no shell
                ["git", "-c", "core.autocrlf=false", *args],
                cwd=self.repo_path,
                input=input_bytes,
                capture_output=True,
                timeout=timeout,
                env=_git_env(extra_env),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise PatchApplicationError(f"git {args[0]} timed out") from exc
        if check and result.returncode != 0:
            raise PatchApplicationError(f"git {args[0]} failed: {_short(result.stderr)}")
        return result
