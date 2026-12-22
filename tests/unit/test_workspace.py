import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from issue_solver.core.exceptions import GitHubClientError, PatchApplicationError
from issue_solver.github import workspace as workspace_module
from issue_solver.github.workspace import WorkspaceManager, _diff_paths

REPO_URL = "https://github.com/octocat/hello-world"
RUN_ID = "550e8400-e29b-41d4-a716-446655440000"

APP_PY = "def add(a, b):\n    return a - b\n"

FIX_DIFF = (
    "--- a/src/app.py\n"
    "+++ b/src/app.py\n"
    "@@ -1,2 +1,2 @@\n"
    " def add(a, b):\n"
    "-    return a - b\n"
    "+    return a + b\n"
)

NEW_FILE_DIFF = "--- /dev/null\n+++ b/src/new.py\n@@ -0,0 +1 @@\n+x = 1\n"


def _git(cwd: Path, *args: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env)


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    """A local git repository standing in for the GitHub remote."""
    path = tmp_path / "origin"
    (path / "src").mkdir(parents=True)
    (path / "README.md").write_bytes(b"# hello\n")
    (path / "src" / "app.py").write_bytes(APP_PY.encode())
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "core.autocrlf", "false")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "init")
    return path


@pytest.fixture
def manager(tmp_path: Path, origin: Path) -> Iterator[WorkspaceManager]:
    """Manager whose network clone is replaced by a clone of the local origin repo."""
    mgr = WorkspaceManager(tmp_path / "workspaces")

    def local_clone(_clone_url: str, dest: Path, _auth_env: dict[str, str] | None = None) -> None:
        subprocess.run(
            ["git", "clone", "-q", "-c", "core.autocrlf=false", str(origin), str(dest)],
            check=True,
            capture_output=True,
        )

    with patch.object(mgr, "_clone", side_effect=local_clone):
        yield mgr


@pytest.fixture
def cloned(manager: WorkspaceManager) -> WorkspaceManager:
    manager.clone_repo(REPO_URL, RUN_ID)
    return manager


# --- clone ----------------------------------------------------------------------------------


def test_clone_creates_workspace_under_root(manager: WorkspaceManager, tmp_path: Path) -> None:
    path = manager.clone_repo(REPO_URL, RUN_ID)

    assert path == (tmp_path / "workspaces" / RUN_ID).resolve()
    assert (path / "src" / "app.py").is_file()
    assert manager.repo_path == path


@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "ssh://git@github.com/o/r", "https://evil.com/o/r"]
)
def test_clone_rejects_invalid_urls_before_running_git(manager: WorkspaceManager, url: str) -> None:
    with pytest.raises(GitHubClientError):
        manager.clone_repo(url, RUN_ID)
    assert not (manager._root / RUN_ID).exists()


@pytest.mark.parametrize("run_id", ["", "..", "../x", "a/b", "a\\b", "a b", "x" * 65, "run;rm"])
def test_invalid_run_ids_are_rejected(manager: WorkspaceManager, run_id: str) -> None:
    with pytest.raises(PatchApplicationError):
        manager.clone_repo(REPO_URL, run_id)
    with pytest.raises(PatchApplicationError):
        manager.cleanup(run_id)


def test_cloning_twice_for_same_run_is_rejected(cloned: WorkspaceManager) -> None:
    with pytest.raises(PatchApplicationError, match="already exists"):
        cloned.clone_repo(REPO_URL, RUN_ID)


def test_real_clone_command_is_shallow_hardened_and_secret_free(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    manager = WorkspaceManager(tmp_path / "ws")

    with patch.object(workspace_module.subprocess, "run") as run:
        run.return_value = MagicMock(returncode=0)
        manager.clone_repo(REPO_URL, RUN_ID)

    command = run.call_args.args[0]
    assert command[:2] == ["git", "clone"]
    assert "--depth" in command
    assert command[command.index("--depth") + 1] == "1"
    assert command[-3:-2] == ["--"]
    assert command[-2] == REPO_URL
    assert "shell" not in run.call_args.kwargs
    env = run.call_args.kwargs["env"]
    assert env["GIT_ALLOW_PROTOCOL"] == "https"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert "GITHUB_TOKEN" not in env
    assert "OPENAI_API_KEY" not in env


def test_clone_with_token_passes_it_only_via_env_and_redacts_errors(tmp_path: Path) -> None:
    with patch.object(workspace_module.subprocess, "run") as run:
        run.return_value = MagicMock(returncode=0)
        WorkspaceManager(tmp_path / "ws").clone_repo(REPO_URL, RUN_ID, token="ghp_privaterepo123")

    command, env = run.call_args.args[0], run.call_args.kwargs["env"]
    assert not any("ghp_privaterepo123" in part for part in command)
    assert env["GIT_CONFIG_KEY_0"] == "http.extraheader"
    assert env["GIT_CONFIG_VALUE_0"].startswith("Authorization: Basic ")
    assert env["GIT_ALLOW_PROTOCOL"] == "https"

    header = env["GIT_CONFIG_VALUE_0"]
    with (
        patch.object(workspace_module.subprocess, "run") as run,
        pytest.raises(GitHubClientError) as info,
    ):
        run.return_value = MagicMock(returncode=128, stderr=f"fatal: bad {header}".encode())
        WorkspaceManager(tmp_path / "ws2").clone_repo(REPO_URL, RUN_ID, token="ghp_privaterepo123")
    assert header not in str(info.value)
    assert "REDACTED" in str(info.value)


def test_clone_failure_is_wrapped_and_leaves_no_directory(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path / "ws")

    with patch.object(workspace_module.subprocess, "run") as run:
        run.return_value = MagicMock(returncode=128, stderr=b"fatal: repository not found")
        with pytest.raises(GitHubClientError, match="repository not found"):
            manager.clone_repo(REPO_URL, RUN_ID)
    assert not (tmp_path / "ws" / RUN_ID).exists()


def test_clone_timeout_is_wrapped(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path / "ws")

    with (
        patch.object(
            workspace_module.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 1)
        ),
        pytest.raises(GitHubClientError, match="timed out"),
    ):
        manager.clone_repo(REPO_URL, RUN_ID)


def test_default_root_comes_from_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path / "from_env"))

    manager = WorkspaceManager()

    assert manager._root == (tmp_path / "from_env").resolve()
    assert manager._root.is_dir()


# --- attach / cleanup -----------------------------------------------------------------------


def test_repo_path_requires_a_workspace(tmp_path: Path) -> None:
    with pytest.raises(PatchApplicationError, match="No active workspace"):
        WorkspaceManager(tmp_path).list_files()


def test_attach_reopens_existing_workspace(cloned: WorkspaceManager) -> None:
    other = WorkspaceManager(cloned._root)

    assert other.attach(RUN_ID) == cloned.repo_path
    assert "src/app.py" in other.list_files()


def test_attach_unknown_run_raises(tmp_path: Path) -> None:
    with pytest.raises(PatchApplicationError, match="No workspace"):
        WorkspaceManager(tmp_path).attach("missing")


def test_cleanup_removes_workspace_including_read_only_git_objects(
    cloned: WorkspaceManager,
) -> None:
    path = cloned.repo_path

    cloned.cleanup(RUN_ID)

    assert not path.exists()
    with pytest.raises(PatchApplicationError):
        _ = cloned.repo_path
    cloned.cleanup(RUN_ID)  # idempotent


def test_cleanup_only_touches_the_given_run(cloned: WorkspaceManager) -> None:
    sibling = cloned._root / "other-run"
    sibling.mkdir()
    (sibling / "keep.txt").write_text("x")

    cloned.cleanup(RUN_ID)

    assert (sibling / "keep.txt").exists()


# --- list / read ----------------------------------------------------------------------------


def test_list_files_is_sorted_and_excludes_git_dir(cloned: WorkspaceManager) -> None:
    (cloned.repo_path / "untracked.txt").write_text("u")

    files = cloned.list_files()

    assert files == ["README.md", "src/app.py", "untracked.txt"]
    assert not any(f.startswith(".git") for f in files)


def test_list_files_is_capped(cloned: WorkspaceManager) -> None:
    assert len(cloned.list_files(max_files=1)) == 1


def test_read_file_safe_returns_content(cloned: WorkspaceManager) -> None:
    assert cloned.read_file_safe("src/app.py") == APP_PY


def test_read_file_safe_truncates(cloned: WorkspaceManager) -> None:
    assert cloned.read_file_safe("src/app.py", max_bytes=3) == "def"


@pytest.mark.parametrize(
    "rel_path",
    [
        "../../etc/passwd",
        "../outside.txt",
        "src/../../outside.txt",
        "/etc/passwd",
        "\\windows\\win.ini",
        "C:\\Windows\\win.ini",
        ".git/config",
        "src/../.git/HEAD",
        ".GIT/config",
        "bad\x00name",
        "",
    ],
)
def test_read_file_safe_blocks_traversal_and_git_dir(
    cloned: WorkspaceManager, rel_path: str
) -> None:
    with pytest.raises(PatchApplicationError):
        cloned.read_file_safe(rel_path)


def test_read_file_safe_rejects_missing_and_directories(cloned: WorkspaceManager) -> None:
    for rel_path in ("nope.py", "src"):
        with pytest.raises(PatchApplicationError, match="not found"):
            cloned.read_file_safe(rel_path)


def test_read_file_safe_blocks_symlink_escape(cloned: WorkspaceManager, tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("top secret")
    try:
        os.symlink(secret, cloned.repo_path / "link.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted on this system")

    with pytest.raises(PatchApplicationError, match="escapes"):
        cloned.read_file_safe("link.txt")


def _link_dir(link: Path, target: Path) -> None:
    """Create a directory symlink, or a junction on Windows when symlinks aren't permitted."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            pytest.skip("symlinks not permitted on this system")
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True
        )


def test_read_file_safe_blocks_directory_link_escape(
    cloned: WorkspaceManager, tmp_path: Path
) -> None:
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    (outside / "secret.txt").write_text("top secret")
    _link_dir(cloned.repo_path / "linkdir", outside)

    with pytest.raises(PatchApplicationError, match="escapes"):
        cloned.read_file_safe("linkdir/secret.txt")


def test_diff_cannot_write_through_a_directory_link(
    cloned: WorkspaceManager, tmp_path: Path
) -> None:
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    _link_dir(cloned.repo_path / "linkdir", outside)
    diff = "--- /dev/null\n+++ b/linkdir/evil.txt\n@@ -0,0 +1 @@\n+pwn\n"

    with pytest.raises(PatchApplicationError, match="escapes"):
        cloned.apply_unified_diff(diff)
    assert not (outside / "evil.txt").exists()


# --- apply / diff ---------------------------------------------------------------------------


def test_apply_diff_edits_file_and_get_diff_reports_it(cloned: WorkspaceManager) -> None:
    cloned.apply_unified_diff(FIX_DIFF)

    assert cloned.read_file_safe("src/app.py") == "def add(a, b):\n    return a + b\n"
    diff = cloned.get_diff()
    assert "--- a/src/app.py" in diff
    assert "-    return a - b" in diff
    assert "+    return a + b" in diff


def test_apply_diff_creates_new_file_and_get_diff_includes_it(cloned: WorkspaceManager) -> None:
    cloned.apply_unified_diff(NEW_FILE_DIFF)

    assert cloned.read_file_safe("src/new.py") == "x = 1\n"
    assert "+++ b/src/new.py" in cloned.get_diff()


def test_diff_without_trailing_newline_is_accepted(cloned: WorkspaceManager) -> None:
    cloned.apply_unified_diff(FIX_DIFF.rstrip("\n"))

    assert "a + b" in cloned.read_file_safe("src/app.py")


def test_get_diff_reflects_direct_edits_and_new_files(cloned: WorkspaceManager) -> None:
    (cloned.repo_path / "README.md").write_bytes(b"# changed\n")
    (cloned.repo_path / "added.txt").write_bytes(b"hi\n")

    diff = cloned.get_diff()

    assert "+# changed" in diff
    assert "+++ b/added.txt" in diff


def test_get_diff_is_empty_without_changes(cloned: WorkspaceManager) -> None:
    assert cloned.get_diff() == ""


def test_failed_patch_raises_and_changes_nothing(cloned: WorkspaceManager) -> None:
    bad = FIX_DIFF.replace("return a - b", "return something else")

    with pytest.raises(PatchApplicationError, match="failed to apply"):
        cloned.apply_unified_diff(bad)
    assert cloned.read_file_safe("src/app.py") == APP_PY


def test_multi_file_patch_is_all_or_nothing(cloned: WorkspaceManager) -> None:
    bad_second = "--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-# nope\n+# new\n"

    with pytest.raises(PatchApplicationError):
        cloned.apply_unified_diff(FIX_DIFF + bad_second)
    assert cloned.read_file_safe("src/app.py") == APP_PY


@pytest.mark.parametrize(
    "diff",
    [
        "--- a/../../evil.txt\n+++ b/../../evil.txt\n@@ -0,0 +1 @@\n+pwn\n",
        "--- /dev/null\n+++ b/../evil.txt\n@@ -0,0 +1 @@\n+pwn\n",
        "--- /dev/null\n+++ b//etc/evil.txt\n@@ -0,0 +1 @@\n+pwn\n",
        "--- /dev/null\n+++ b/.git/hooks/pre-commit\n@@ -0,0 +1 @@\n+#!/bin/sh\n",
        "--- /dev/null\n+++ b/.git/config\n@@ -0,0 +1 @@\n+x\n",
        "--- a/src/app.py\n+++ b/src/app.py\nrename to ../moved.py\n",
        'diff --git "a/x y" "b/x y"\n--- "a/x y"\n+++ "b/x y"\n',
        "diff --git a/src/app.py b/../evil.py\nrename from src/app.py\nrename to ../evil.py\n",
        "new file mode 120000\n--- /dev/null\n+++ b/link\n@@ -0,0 +1 @@\n+/etc/passwd\n",
        "just some prose, no diff here",
        "",
        "   \n",
    ],
)
def test_malicious_or_malformed_diffs_are_rejected(
    cloned: WorkspaceManager, diff: str, tmp_path: Path
) -> None:
    with pytest.raises(PatchApplicationError):
        cloned.apply_unified_diff(diff)

    assert not (tmp_path / "evil.txt").exists()
    assert not (cloned.repo_path / "link").exists()
    assert cloned.get_diff() == ""


def test_oversized_diff_is_rejected(cloned: WorkspaceManager) -> None:
    huge = "--- /dev/null\n+++ b/big.txt\n@@ -0,0 +1 @@\n+" + "x" * 1_000_001 + "\n"

    with pytest.raises(PatchApplicationError, match="too large"):
        cloned.apply_unified_diff(huge)


def test_git_timeout_is_wrapped(cloned: WorkspaceManager) -> None:
    with (
        patch.object(
            workspace_module.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 1)
        ),
        pytest.raises(PatchApplicationError, match="timed out"),
    ):
        cloned.get_diff()


def test_get_diff_failure_is_wrapped(cloned: WorkspaceManager) -> None:
    with patch.object(workspace_module.subprocess, "run") as run:
        run.return_value = MagicMock(returncode=1, stderr=b"boom")
        with pytest.raises(PatchApplicationError, match="boom"):
            cloned.get_diff()


# --- reset_changes --------------------------------------------------------------------------


def test_reset_changes_discards_edits_new_files_and_staged_state(
    cloned: WorkspaceManager,
) -> None:
    root = cloned.repo_path
    cloned.apply_unified_diff(FIX_DIFF)
    cloned.apply_unified_diff(NEW_FILE_DIFF)
    (root / "README.md").write_bytes(b"# changed\n")
    (root / "scratch").mkdir()
    (root / "scratch" / "tmp.txt").write_text("x")
    cloned.get_diff()  # stages intent-to-add entries for the new files

    cloned.reset_changes()

    assert (root / "src" / "app.py").read_text() == APP_PY
    assert (root / "README.md").read_bytes() == b"# hello\n"
    assert not (root / "src" / "new.py").exists()
    assert not (root / "scratch").exists()
    assert cloned.get_diff() == ""


def test_reset_changes_on_a_clean_workspace_is_a_no_op(cloned: WorkspaceManager) -> None:
    cloned.reset_changes()
    cloned.reset_changes()

    assert cloned.get_diff() == ""
    assert cloned.list_files() == ["README.md", "src/app.py"]


def test_reset_changes_keeps_the_git_directory_and_allows_a_new_patch(
    cloned: WorkspaceManager,
) -> None:
    cloned.apply_unified_diff(FIX_DIFF)

    cloned.reset_changes()
    cloned.apply_unified_diff(FIX_DIFF)

    assert (cloned.repo_path / ".git").is_dir()
    assert "return a + b" in cloned.read_file_safe("src/app.py")


def test_reset_changes_requires_an_active_workspace(tmp_path: Path) -> None:
    with pytest.raises(PatchApplicationError, match="No active workspace"):
        WorkspaceManager(tmp_path).reset_changes()


def test_reset_changes_failure_is_wrapped(cloned: WorkspaceManager) -> None:
    with patch.object(workspace_module.subprocess, "run") as run:
        run.return_value = MagicMock(returncode=128, stderr=b"fatal: unable to reset")
        with pytest.raises(PatchApplicationError, match="unable to reset"):
            cloned.reset_changes()


# --- _diff_paths ----------------------------------------------------------------------------


def test_diff_paths_extracts_and_strips_prefixes() -> None:
    paths = _diff_paths(
        "diff --git a/x.py b/x.py\n--- a/x.py\t2020-01-01\n+++ b/x.py\n"
        "--- /dev/null\n+++ b/dir/new.py\nrename from old.py\nrename to new.py\n"
    )

    assert paths == ["x.py", "x.py", "x.py", "x.py", "dir/new.py", "old.py", "new.py"]
