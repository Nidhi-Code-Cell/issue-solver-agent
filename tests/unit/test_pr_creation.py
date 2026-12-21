import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from github import GithubException

from issue_solver.core.config import Settings
from issue_solver.core.exceptions import GitHubClientError, PatchApplicationError
from issue_solver.github import client as client_module
from issue_solver.github import workspace as workspace_module
from issue_solver.github.client import (
    GitHubClient,
    build_branch_name,
    build_pr_body,
    open_pull_request,
    validate_branch_name,
)
from issue_solver.github.workspace import WorkspaceManager

REPO_URL = "https://github.com/octocat/hello-world"
RUN_ID = "550e8400-e29b-41d4-a716-446655440000"
BRANCH = "fix/issue-42-550e8400"

FIX_DIFF = (
    "--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n"
    " def add(a, b):\n-    return a - b\n+    return a + b\n"
)

REAL_RUN = subprocess.run


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    result = REAL_RUN(["git", *args], cwd=cwd, check=True, capture_output=True, env=env, text=True)
    return result.stdout.strip()


# --- local bare "remote" + workspace --------------------------------------------------------


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    """A bare repository standing in for GitHub; main has one commit."""
    seed = tmp_path / "seed"
    seed.mkdir()
    (seed / "app.py").write_bytes(b"def add(a, b):\n    return a - b\n")
    _git(seed, "init", "-q", "-b", "main")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-q", "-m", "init")
    bare = tmp_path / "remote.git"
    _git(tmp_path, "clone", "-q", "--bare", str(seed), str(bare))
    return bare


@pytest.fixture
def workspace(tmp_path: Path, remote: Path) -> Iterator[WorkspaceManager]:
    manager = WorkspaceManager(tmp_path / "workspaces")

    def local_clone(_clone_url: str, dest: Path, _auth_env: dict[str, str] | None = None) -> None:
        _git(tmp_path, "clone", "-q", "-c", "core.autocrlf=false", str(remote), str(dest))

    with patch.object(manager, "_clone", side_effect=local_clone):
        manager.clone_repo(REPO_URL, RUN_ID)
    yield manager


# --- branch naming --------------------------------------------------------------------------


def test_build_branch_name_uses_issue_and_run_prefix() -> None:
    assert build_branch_name(42, RUN_ID) == BRANCH


@pytest.mark.parametrize(
    "name",
    [
        "main",
        "master",
        "origin/main",
        "refs/heads/main",
        "fix/issue-1",
        "fix/issue-1-",
        "fix/issue-0-abcd1234",
        "fix/issue--5-abcd1234",
        "fix/issue-1-abcdefghi",
        "fix/issue-1-ab cd",
        "fix/issue-1-../main",
        "fix/issue-1-ab\n",
        "feature/issue-1-abcd1234",
        "--force",
        "",
    ],
)
def test_invalid_branch_names_are_rejected(name: str) -> None:
    with pytest.raises(GitHubClientError):
        validate_branch_name(name)


def test_build_branch_name_rejects_bad_input() -> None:
    with pytest.raises(GitHubClientError):
        build_branch_name(0, RUN_ID)
    with pytest.raises(GitHubClientError):
        build_branch_name(1, "../../x")


# --- create_branch_and_push (real git, local bare remote) -----------------------------------


def test_commit_is_pushed_to_feature_branch_and_main_is_untouched(
    workspace: WorkspaceManager, remote: Path
) -> None:
    main_before = _git(remote, "rev-parse", "main")
    workspace.apply_unified_diff(FIX_DIFF)

    sha = workspace.create_branch_and_push(BRANCH, "fix: correct add() (#42)")

    assert _git(remote, "rev-parse", BRANCH) == sha
    assert _git(remote, "rev-parse", "main") == main_before
    assert _git(remote, "branch", "--list").replace("*", "").split() == [
        "fix/issue-42-550e8400",
        "main",
    ]
    assert _git(remote, "log", "-1", "--format=%an <%ae>|%s", BRANCH) == (
        "Issue Solver Agent <issue-solver-agent@users.noreply.github.com>|fix: correct add() (#42)"
    )
    assert "return a + b" in _git(remote, "show", f"{BRANCH}:app.py")


def test_new_files_are_committed_but_build_artifacts_are_not(
    workspace: WorkspaceManager, remote: Path
) -> None:
    root = workspace.repo_path
    (root / "new_module.py").write_bytes(b"x = 1\n")
    (root / "__pycache__").mkdir()
    (root / "__pycache__" / "app.cpython-312.pyc").write_bytes(b"\x00")
    (root / ".pytest_cache").mkdir()
    (root / ".pytest_cache" / "v").write_bytes(b"1")
    (root / ".coverage").write_bytes(b"c")

    workspace.create_branch_and_push(BRANCH, "feat: add module")

    assert _git(remote, "ls-tree", "-r", "--name-only", BRANCH).splitlines() == [
        "app.py",
        "new_module.py",
    ]


def test_artifact_ignore_rules_are_written_once(workspace: WorkspaceManager) -> None:
    workspace._ignore_build_artifacts()
    workspace._ignore_build_artifacts()

    lines = (workspace.repo_path / ".git" / "info" / "exclude").read_text().splitlines()
    assert lines.count("__pycache__/") == 1


def test_no_changes_raises_and_pushes_nothing(workspace: WorkspaceManager, remote: Path) -> None:
    with pytest.raises(PatchApplicationError, match="No changes"):
        workspace.create_branch_and_push(BRANCH, "nothing")

    assert _git(remote, "branch", "--list").replace("*", "").split() == ["main"]


@pytest.mark.parametrize("name", ["main", "master", "fix/issue-1", "feature/x"])
def test_pushing_to_main_or_unconventional_branch_is_refused(
    workspace: WorkspaceManager, remote: Path, name: str
) -> None:
    main_before = _git(remote, "rev-parse", "main")
    workspace.apply_unified_diff(FIX_DIFF)

    with pytest.raises(GitHubClientError):
        workspace.create_branch_and_push(name, "msg")

    assert _git(remote, "rev-parse", "main") == main_before
    assert _git(workspace.repo_path, "branch", "--show-current") == "main"


@pytest.mark.parametrize("message", ["", "   ", "x" * 2001])
def test_bad_commit_messages_are_rejected(workspace: WorkspaceManager, message: str) -> None:
    workspace.apply_unified_diff(FIX_DIFF)

    with pytest.raises(PatchApplicationError, match="Commit message"):
        workspace.create_branch_and_push(BRANCH, message)


def test_existing_branch_is_not_overwritten(workspace: WorkspaceManager) -> None:
    workspace.apply_unified_diff(FIX_DIFF)
    _git(workspace.repo_path, "branch", BRANCH)

    with pytest.raises(PatchApplicationError):
        workspace.create_branch_and_push(BRANCH, "msg")


def test_push_failure_is_wrapped(workspace: WorkspaceManager, remote: Path) -> None:
    workspace.apply_unified_diff(FIX_DIFF)
    _git(workspace.repo_path, "remote", "set-url", "origin", str(remote.parent / "gone.git"))

    with pytest.raises(GitHubClientError, match="git push failed"):
        workspace.create_branch_and_push(BRANCH, "msg")


# --- push command safety (git calls intercepted) --------------------------------------------


def _intercept_push(
    workspace: WorkspaceManager,
) -> tuple[list[tuple[list[str], dict[str, Any]]], Any]:
    """Run real git for everything except `push`, which is recorded and faked as success."""
    pushes: list[tuple[list[str], dict[str, Any]]] = []

    def fake_run(argv: list[str], **kwargs: Any) -> Any:
        if "push" in argv:
            pushes.append((argv, kwargs))
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        return REAL_RUN(argv, **kwargs)

    return pushes, patch.object(workspace_module.subprocess, "run", side_effect=fake_run)


def test_push_is_explicit_unforced_and_carries_token_only_in_env(
    workspace: WorkspaceManager,
) -> None:
    _git(workspace.repo_path, "remote", "set-url", "origin", REPO_URL)
    workspace.apply_unified_diff(FIX_DIFF)
    pushes, interceptor = _intercept_push(workspace)

    with interceptor:
        workspace.create_branch_and_push(BRANCH, "msg", token="ghp_supersecret123")

    argv, kwargs = pushes[0]
    refspec = f"refs/heads/{BRANCH}:refs/heads/{BRANCH}"
    assert argv[-2:] == ["origin", refspec]
    assert "--no-verify" in argv
    assert not any(flag in argv for flag in ("--force", "-f", "--force-with-lease", "--mirror"))
    assert not any("ghp_supersecret123" in part for part in argv)
    assert "shell" not in kwargs
    env = kwargs["env"]
    assert env["GIT_CONFIG_KEY_0"] == "http.extraheader"
    assert env["GIT_CONFIG_VALUE_0"].startswith("Authorization: Basic ")
    assert "ghp_supersecret123" not in env["GIT_CONFIG_VALUE_0"]  # only base64-encoded


def test_token_is_never_sent_to_a_non_github_remote(
    workspace: WorkspaceManager, remote: Path
) -> None:
    workspace.apply_unified_diff(FIX_DIFF)  # origin is the local bare repo

    with pytest.raises(GitHubClientError):
        workspace.create_branch_and_push(BRANCH, "msg", token="ghp_supersecret123")

    assert _git(remote, "branch", "--list").replace("*", "").split() == ["main"]


def test_push_error_output_is_redacted(workspace: WorkspaceManager) -> None:
    _git(workspace.repo_path, "remote", "set-url", "origin", REPO_URL)
    workspace.apply_unified_diff(FIX_DIFF)

    def fake_run(argv: list[str], **kwargs: Any) -> Any:
        if "push" in argv:
            return SimpleNamespace(
                returncode=1, stdout=b"", stderr=b"fatal: auth failed for ghp_supersecret123"
            )
        return REAL_RUN(argv, **kwargs)

    with (
        patch.object(workspace_module.subprocess, "run", side_effect=fake_run),
        pytest.raises(GitHubClientError) as info,
    ):
        workspace.create_branch_and_push(BRANCH, "msg", token="ghp_supersecret123")

    assert "ghp_supersecret123" not in str(info.value)


# --- open_pull_request ----------------------------------------------------------------------


def _client() -> tuple[GitHubClient, MagicMock, MagicMock]:
    github = MagicMock()
    repo = github.get_repo.return_value
    repo.default_branch = "main"
    pull_request = repo.create_pull.return_value
    pull_request.html_url = "https://github.com/octocat/hello-world/pull/99"
    return GitHubClient(github=github), repo, pull_request


def test_open_pull_request_creates_pr_and_returns_url() -> None:
    client, repo, pull_request = _client()

    url = client.open_pull_request(REPO_URL, BRANCH, "Fix pagination", "body", "develop")

    assert url == "https://github.com/octocat/hello-world/pull/99"
    repo.create_pull.assert_called_once_with(
        base="develop", head=BRANCH, title="Fix pagination", body="body"
    )
    # Opening a PR is the only thing the agent does: no merge, approve or review calls.
    assert [call[0] for call in repo.method_calls] == ["create_pull"]
    assert pull_request.method_calls == []


def test_base_branch_defaults_to_repository_default() -> None:
    client, repo, _ = _client()
    repo.default_branch = "trunk"

    client.open_pull_request(REPO_URL, BRANCH, "t", "b")

    assert repo.create_pull.call_args.kwargs["base"] == "trunk"


def test_title_and_body_are_length_capped() -> None:
    client, repo, _ = _client()

    client.open_pull_request(REPO_URL, BRANCH, "t" * 1000, "b" * 100_000)

    kwargs = repo.create_pull.call_args.kwargs
    assert len(kwargs["title"]) == 256
    assert len(kwargs["body"]) == 60_000


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"branch_name": "main"}, "Branch name"),
        ({"repo_url": "file:///etc/passwd"}, "repository URL"),
        ({"title": "   "}, "title"),
        ({"base_branch": "--evil"}, "base branch"),
        ({"base_branch": "a/../b"}, "base branch"),
        ({"base_branch": BRANCH}, "base branch"),
    ],
)
def test_invalid_pull_request_input_never_reaches_github(
    kwargs: dict[str, str], match: str
) -> None:
    client, repo, _ = _client()
    args = {"repo_url": REPO_URL, "branch_name": BRANCH, "title": "t", "body": "b"}
    args.update(kwargs)

    with pytest.raises(GitHubClientError, match=match):
        client.open_pull_request(**args)  # type: ignore[arg-type]
    repo.create_pull.assert_not_called()


def test_github_errors_are_wrapped_with_message_but_not_secrets() -> None:
    client, repo, _ = _client()
    repo.create_pull.side_effect = GithubException(
        422, {"message": "A pull request already exists for ghp_leak123"}, {"X-Token": "t"}
    )

    with pytest.raises(GitHubClientError) as info:
        client.open_pull_request(REPO_URL, BRANCH, "t", "b")

    text = str(info.value)
    assert "HTTP 422" in text
    assert "already exists" in text
    assert "ghp_leak123" not in text


def test_non_dict_error_data_is_handled() -> None:
    client, repo, _ = _client()
    repo.create_pull.side_effect = GithubException(500, "oops", None)

    with pytest.raises(GitHubClientError, match="HTTP 500"):
        client.open_pull_request(REPO_URL, BRANCH, "t", "b")


def test_open_pull_request_function_uses_settings_token() -> None:
    settings = Settings(_env_file=None, github_token="ghp_fromsettings")  # type: ignore[call-arg]
    fake = MagicMock(spec=GitHubClient)
    fake.open_pull_request.return_value = "https://example/pr/1"

    with patch.object(client_module, "GitHubClient", return_value=fake) as client_cls:
        url = open_pull_request(REPO_URL, BRANCH, "t", "b", "main", settings=settings)

    client_cls.assert_called_once_with(token="ghp_fromsettings")
    fake.open_pull_request.assert_called_once_with(REPO_URL, BRANCH, "t", "b", "main")
    assert url == "https://example/pr/1"


def test_open_pull_request_function_accepts_injected_client() -> None:
    client, _, _ = _client()

    assert open_pull_request(REPO_URL, BRANCH, "t", "b", client=client).endswith("/pull/99")


# --- build_pr_body --------------------------------------------------------------------------


def test_pr_body_has_issue_reference_root_cause_and_test_status() -> None:
    body = build_pr_body(42, "Slice bound excludes the last item.", True, "12 passed in 0.4s")

    assert body.startswith("Closes #42")
    assert "Slice bound excludes the last item." in body
    assert "Status: **Passed**" in body
    assert "12 passed in 0.4s" in body
    assert "never merges" in body


@pytest.mark.parametrize(
    ("passed", "label"), [(True, "Passed"), (False, "Failed"), (None, "Not run")]
)
def test_pr_body_reports_each_test_status(passed: bool | None, label: str) -> None:
    assert f"Status: **{label}**" in build_pr_body(1, "cause", passed)


def test_pr_body_defangs_closing_keywords_from_untrusted_text() -> None:
    body = build_pr_body(42, "Also fixes #7 and Resolves: octocat/other#8", True)

    assert "Closes #42" in body
    assert "fixes \\#7" in body
    assert "Resolves: octocat/other\\#8" in body
    assert body.count("Closes #") == 1


def test_pr_body_redacts_secrets_and_fences_output() -> None:
    body = build_pr_body(1, "token ghp_abc123def used", False, "out ``` break sk-ant-xyz")

    assert "ghp_abc123def" not in body
    assert "sk-ant-xyz" not in body
    assert body.count("```") == 2  # only our own opening and closing fence


def test_pr_body_truncates_sections_and_handles_empty_root_cause() -> None:
    assert "Not provided." in build_pr_body(1, "   ", None)
    assert len(build_pr_body(1, "x" * 50_000, True)) < 6_000


def test_pr_body_rejects_bad_issue_number() -> None:
    with pytest.raises(GitHubClientError):
        build_pr_body(0, "cause", True)


# --- hard safety rule: no merge code --------------------------------------------------------


@pytest.mark.parametrize("module", [client_module, workspace_module])
def test_modules_contain_no_merge_or_force_push_code(module: Any) -> None:
    source = Path(module.__file__).read_text(encoding="utf-8")
    code = "\n".join(
        line for line in source.splitlines() if not line.strip().startswith(("#", '"', "'"))
    )

    assert ".merge(" not in code
    assert "merge_pull" not in code
    assert '"--force"' not in code
    assert '"-f"' not in code


def test_client_exposes_no_merge_style_methods() -> None:
    public = [n for n in dir(GitHubClient) if not n.startswith("_")]

    assert not [n for n in public if "merge" in n or "approve" in n]
