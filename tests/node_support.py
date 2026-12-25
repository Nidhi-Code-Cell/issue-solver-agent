"""Shared fakes and builders for the graph-node tests. No network, LLM or Docker is used."""

import os
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import BaseMessage
from langchain_core.runnables import RunnableLambda
from pydantic import Field

from issue_solver.agent.nodes.common import NodeDeps
from issue_solver.agent.state import AgentState
from issue_solver.db.repository import RunRepository
from issue_solver.github.client import GitHubClient
from issue_solver.github.schemas import IssueContext
from issue_solver.github.workspace import WorkspaceManager
from issue_solver.sandbox.runner import DockerSandboxRunner, SandboxResult

REPO_URL = "https://github.com/octocat/hello-world"
RUN_ID = "11111111-2222-3333-4444-555555555555"

PAGINATION = (
    "def paginate(items, page, page_size):\n"
    '    """Return the items on a 1-based page."""\n'
    "    start = (page - 1) * page_size\n"
    "    end = start + page_size - 1\n"
    "    return items[start:end]\n"
)
TEST_FILE = (
    "from pagination import paginate\n"
    "\n\n"
    "def test_first():\n"
    "    assert paginate([1, 2, 3], 1, 2) == [1, 2]\n"
)

FIX_EDIT = {
    "path": "pagination.py",
    "search": "    end = start + page_size - 1\n",
    "replace": "    end = start + page_size\n",
}
PLAN = {
    "root_cause": "end index subtracts one",
    "implementation_plan": "1. remove the - 1 in paginate()",
    "candidate_files": ["pagination.py"],
}


class ScriptedChatModel(FakeListChatModel):
    """FakeListChatModel whose structured output follows a script and records every prompt.

    Each script item is a dict (validated against the requested schema), a ready model
    instance, or an exception that is raised instead of answering.
    """

    script: list[Any] = Field(default_factory=list)
    calls: list[list[BaseMessage]] = Field(default_factory=list)

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:
        def respond(messages: Any) -> Any:
            self.calls.append(list(messages))
            if not self.script:
                raise AssertionError("ScriptedChatModel ran out of scripted answers")
            item = self.script.pop(0)
            if isinstance(item, Exception):
                raise item
            if isinstance(item, dict):
                return schema.model_validate(item)
            return item

        return RunnableLambda(respond)


def scripted_llm(*script: Any) -> ScriptedChatModel:
    return ScriptedChatModel(responses=["unused"], script=list(script))


def human_text(model: ScriptedChatModel, call: int = 0) -> str:
    """The user message of the n-th request the model received."""
    return str(model.calls[call][1].content)


def system_text(model: ScriptedChatModel, call: int = 0) -> str:
    return str(model.calls[call][0].content)


# --- state, git, database --------------------------------------------------------------------


def make_state(**overrides: Any) -> AgentState:
    state: AgentState = {
        "run_id": RUN_ID,
        "repo_url": REPO_URL,
        "issue_number": 42,
        "workspace_path": "",
        "test_command": "pytest",
        "sandbox_image": "",
        "setup_command": "",
        "max_retries": 3,
        "retry_count": 0,
        "issue_title": "paginate() drops the last item",
        "issue_body": "Every page is one item short.",
        "issue_labels": ["bug"],
        "issue_comments": ["same here"],
        "candidate_files": [],
        "root_cause": "",
        "implementation_plan": "",
        "diff_patch": "",
        "test_passed": False,
        "test_output": "",
        "failure_analysis": "",
        "human_approved": None,
        "human_comment": None,
        "branch_name": None,
        "pr_url": None,
        "error_message": None,
    }
    state.update(overrides)  # type: ignore[typeddict-item]
    return state


def git(cwd: Path, *args: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env)


def make_origin(path: Path, files: dict[str, bytes] | None = None) -> Path:
    """A local git repository standing in for the GitHub remote."""
    files = (
        files
        if files is not None
        else {
            "pagination.py": PAGINATION.encode(),
            "test_pagination.py": TEST_FILE.encode(),
            "README.md": b"# demo\n",
        }
    )
    path.mkdir(parents=True, exist_ok=True)
    for rel, data in files.items():
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "core.autocrlf", "false")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "init", "--allow-empty")
    return path


def make_bare_remote(origin: Path, destination: Path) -> Path:
    """A bare repository cloned from ``origin``: a remote that accepts pushes, like GitHub."""
    subprocess.run(
        ["git", "clone", "-q", "--bare", str(origin), str(destination)],
        check=True,
        capture_output=True,
    )
    return destination


def remote_branches(remote: Path) -> list[str]:
    """Branch names that exist in a (bare) remote repository."""
    result = subprocess.run(
        ["git", "branch", "--format=%(refname:short)"],
        cwd=remote,
        check=True,
        capture_output=True,
        text=True,
    )
    return sorted(line.strip() for line in result.stdout.splitlines() if line.strip())


def remote_file(remote: Path, branch: str, path: str) -> str:
    """Contents of ``path`` on ``branch`` in the remote."""
    result = subprocess.run(
        ["git", "show", f"{branch}:{path}"],
        cwd=remote,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def local_workspace(root: Path, origin: Path) -> tuple[WorkspaceManager, MagicMock]:
    """A real WorkspaceManager whose network clone is replaced by a clone of ``origin``."""
    manager = WorkspaceManager(root)
    clone_calls = MagicMock()

    def local_clone(_url: str, dest: Path, auth_env: dict[str, str] | None = None) -> None:
        clone_calls(auth_env)
        subprocess.run(
            ["git", "clone", "-q", "-c", "core.autocrlf=false", str(origin), str(dest)],
            check=True,
            capture_output=True,
        )

    patcher = patch.object(manager, "_clone", side_effect=local_clone)
    patcher.start()
    return manager, clone_calls


def issue_context(**overrides: Any) -> IssueContext:
    values: dict[str, Any] = {
        "repo_url": REPO_URL,
        "issue_number": 42,
        "title": "paginate() drops the last item",
        "body": "Every page is one item short.",
        "labels": ["bug"],
        "comments": ["same here"],
    }
    values.update(overrides)
    return IssueContext(**values)


def fake_github(context: IssueContext | Exception | None = None) -> MagicMock:
    github = MagicMock(spec=GitHubClient)
    if isinstance(context, Exception):
        github.fetch_issue.side_effect = context
    else:
        github.fetch_issue.return_value = context or issue_context()
    return github


def build_deps(
    repository: RunRepository,
    workspace: WorkspaceManager,
    llm: ScriptedChatModel | None = None,
    github: MagicMock | None = None,
    token: str | None = None,
    sandbox: MagicMock | None = None,
) -> NodeDeps:
    return NodeDeps(
        repository=repository,
        github=github or fake_github(),
        workspace=workspace,
        llm=llm or scripted_llm(),
        github_token=token,
        sandbox=sandbox,  # type: ignore[arg-type]
    )


def events_of(repository: RunRepository, node: str | None = None) -> list[tuple[str, str, str]]:
    return [
        (e.node_name, e.event_type, e.message)
        for e in repository.list_events(RUN_ID)
        if node is None or e.node_name == node
    ]


# --- sandbox ---------------------------------------------------------------------------------


def sandbox_result(passed: bool = True, **overrides: Any) -> SandboxResult:
    values: dict[str, Any] = {
        "passed": passed,
        "exit_code": 0 if passed else 1,
        "timed_out": False,
        "oom_killed": False,
        "output": "3 passed in 0.05s" if passed else "1 failed, 2 passed in 0.05s",
        "summary": "" if passed else "FAILED test_x.py::test_a - assert 1 == 2",
        "duration_seconds": 1.5,
    }
    values.update(overrides)
    return SandboxResult(**values)


def fake_sandbox(*results: Any) -> MagicMock:
    """A runner double: yields the given results (or raises exceptions) one call at a time."""
    sandbox = MagicMock(spec=DockerSandboxRunner)
    sandbox.run_tests.side_effect = list(results)
    return sandbox


def content_based_sandbox(workspace_root: Path, fixed_marker: str) -> MagicMock:
    """A runner double whose verdict depends on what is really in the workspace.

    Tests "pass" only when ``pagination.py`` contains ``fixed_marker``, so a loop test proves the
    patch really reached the files the sandbox would mount.
    """
    sandbox = MagicMock(spec=DockerSandboxRunner)

    def run(workspace_path: str, command: str, timeout_seconds: int | None = None) -> SandboxResult:
        text = (Path(workspace_path) / "pagination.py").read_text()
        ok = fixed_marker in text
        return sandbox_result(
            ok,
            output=f"saw: {text.splitlines()[3].strip()}",
            summary="" if ok else "FAILED test_pagination.py::test_last_partial_page",
        )

    sandbox.run_tests.side_effect = run
    return sandbox
