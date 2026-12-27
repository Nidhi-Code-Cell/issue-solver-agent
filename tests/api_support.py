"""Shared harness for the API tests: a running app on real parts, with the outside world faked.

Real: the FastAPI app, the LangGraph workflow, the SQLite database, the SQLite checkpoint file,
the git workspaces and a bare git repository that accepts pushes (standing in for GitHub).
Faked: the LLM, the GitHub API, the Docker sandbox and Docker's health probe.
"""

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from issue_solver.api.executor import GraphRunExecutor, build_node_deps
from issue_solver.api.main import create_app
from issue_solver.core.config import Settings
from issue_solver.db.checkpointer import create_checkpointer
from issue_solver.db.repository import RunRepository
from issue_solver.db.session import SessionLocal
from issue_solver.github.workspace import WorkspaceManager
from node_support import (
    FIX_EDIT,
    PLAN,
    build_deps,
    content_based_sandbox,
    fake_github,
    local_workspace,
    make_bare_remote,
    make_origin,
    scripted_llm,
)

REPO = "https://github.com/octocat/hello-world"
PR_URL = "https://github.com/octocat/hello-world/pull/99"
FIXED_LINE = "    end = start + page_size\n"
GOOD_PATCH = {"edits": [FIX_EDIT]}
UUID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
ISO_Z = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$"
APPROVE = {"approved": True, "reviewer": "alice", "comment": "Looks clean."}
REJECT = {"approved": False, "reviewer": "bob", "comment": "Not this way."}


class Api:
    """A running app plus the fakes behind it, so tests can inspect what the agent touched."""

    def __init__(
        self,
        client: TestClient,
        engine: Engine,
        github: MagicMock,
        llm: Any,
        remote: Path,
        sandbox: Any,
    ) -> None:
        self.client = client
        self.engine = engine
        self.github = github
        self.llm = llm
        self.remote = remote
        self.sandbox = sandbox

    def submit(self, **overrides: Any) -> dict[str, Any]:
        response = self.client.post("/api/v1/runs", json=self.body(**overrides))
        assert response.status_code == 202, response.text
        return dict(response.json())

    def approve(self, run_id: str, **overrides: Any) -> Any:
        body = {**APPROVE, **overrides}
        return self.client.post(f"/api/v1/runs/{run_id}/approve", json=body)

    def cancel(self, run_id: str) -> Any:
        return self.client.post(f"/api/v1/runs/{run_id}/cancel")

    def detail(self, run_id: str) -> dict[str, Any]:
        return dict(self.client.get(f"/api/v1/runs/{run_id}").json())

    def events(self, run_id: str) -> list[dict[str, Any]]:
        return list(self.client.get(f"/api/v1/runs/{run_id}/events").json()["events"])

    @staticmethod
    def body(**overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {"repo_url": REPO, "issue_number": 42}
        body.update(overrides)
        return body

    def run_count(self) -> int:
        with SessionLocal(bind=self.engine) as session:
            return RunRepository(session).list_runs(limit=1)[1]

    def repository(self) -> RunRepository:
        """A repository on its own session, to read or change rows directly."""
        return RunRepository(SessionLocal(bind=self.engine))


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": f"sqlite:///{tmp_path / 'api.db'}",
        "checkpoint_db_path": tmp_path / "checkpoints.db",
        "workspace_root": tmp_path / "ws",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def build_api(
    tmp_path: Path,
    engine: Engine,
    *,
    llm: Any = None,
    sandbox: Any = None,
    github: Any = None,
    docker_up: bool = True,
    real_deps: bool = False,
    settings: Settings | None = None,
    cleanup: Any = None,
) -> tuple[TestClient, Api]:
    """Start an app (its lifespan runs when the client is entered by the caller)."""
    settings = settings or make_settings(tmp_path)
    remote = tmp_path / "remote.git"
    if not remote.exists():  # a second app in the same test reuses the same "GitHub"
        make_bare_remote(make_origin(tmp_path / "origin"), remote)
    fake_llm = llm if llm is not None else scripted_llm(dict(PLAN), GOOD_PATCH)
    fake_gh = github if github is not None else fake_github()
    if github is None:
        fake_gh.open_pull_request.return_value = PR_URL
    fake_sandbox = sandbox or content_based_sandbox(tmp_path / "ws", FIXED_LINE)
    checkpointer = create_checkpointer(settings)

    def session_factory() -> Session:
        return SessionLocal(bind=engine)

    def fake_deps(repository: RunRepository, user_id: str | None = None) -> Any:
        workspace, _ = local_workspace(tmp_path / "ws", remote)
        return build_deps(repository, workspace, llm=fake_llm, github=fake_gh, sandbox=fake_sandbox)

    deps_factory = (
        (lambda repo, user_id: build_node_deps(settings, repo, user_id)) if real_deps else fake_deps
    )
    cleaner = cleanup or (lambda run_id: WorkspaceManager(tmp_path / "ws").cleanup(run_id))
    executor = GraphRunExecutor(session_factory, deps_factory, checkpointer, cleaner)
    app = create_app(
        settings,
        engine=engine,
        executor=executor,
        checkpointer=checkpointer,
        docker_check=lambda: docker_up,
        configure_logs=False,
    )
    client = TestClient(app)
    return client, Api(client, engine, fake_gh, fake_llm, remote, fake_sandbox)
