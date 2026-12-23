"""API contract tests (API_CONTRACTS.md): health, submit, list, detail and events.

The app, the graph, the database, the checkpoint file and the git workspace are real. The LLM,
the GitHub API, the Docker sandbox and Docker's health probe are faked. ``TestClient`` waits for
FastAPI's background task, so after ``POST /api/v1/runs`` returns the run has already advanced
to its next stopping point (here: waiting for human approval).
"""

import logging
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from issue_solver import __version__
from issue_solver.api.executor import GraphRunExecutor, build_node_deps
from issue_solver.api.main import create_app
from issue_solver.core.config import Settings
from issue_solver.core.exceptions import GitHubClientError
from issue_solver.db.checkpointer import create_checkpointer
from issue_solver.db.models import Base
from issue_solver.db.repository import RunRepository
from issue_solver.db.session import SessionLocal, create_db_engine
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
FIXED_LINE = "    end = start + page_size\n"
GOOD_PATCH = {"edits": [FIX_EDIT]}
UUID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
ISO_Z = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$"

DETAIL_KEYS = [
    "run_id", "repo_url", "issue_number", "issue_title", "status", "root_cause",
    "implementation_plan", "diff_patch", "test_passed", "test_output", "retry_count",
    "max_retries", "branch_name", "pr_url", "error_message", "created_at", "updated_at",
]  # fmt: skip
SUMMARY_KEYS = [
    "run_id", "repo_url", "issue_number", "status", "retry_count", "pr_url",
    "created_at", "updated_at",
]  # fmt: skip


class Api:
    """A running app plus the fakes behind it, so tests can inspect what the agent touched."""

    def __init__(self, client: TestClient, engine: Engine, github: MagicMock, llm: Any) -> None:
        self.client = client
        self.engine = engine
        self.github = github
        self.llm = llm

    def submit(self, **overrides: Any) -> dict[str, Any]:
        response = self.client.post("/api/v1/runs", json=self.body(**overrides))
        assert response.status_code == 202, response.text
        return dict(response.json())

    @staticmethod
    def body(**overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {"repo_url": REPO, "issue_number": 42}
        body.update(overrides)
        return body

    def run_count(self) -> int:
        with SessionLocal(bind=self.engine) as session:
            return RunRepository(session).list_runs(limit=1)[1]


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'api.db'}")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'api.db'}",
        checkpoint_db_path=tmp_path / "checkpoints.db",
        workspace_root=tmp_path / "ws",
        **overrides,
    )


@pytest.fixture
def make_api(tmp_path: Path, engine: Engine) -> Iterator[Any]:
    """Factory for a running API. ``llm_script`` and friends shape the fake agent."""
    clients: list[TestClient] = []

    def build(
        *,
        llm: Any = None,
        sandbox: Any = None,
        github: Any = None,
        docker_up: bool = True,
        real_deps: bool = False,
        settings: Settings | None = None,
    ) -> Api:
        settings = settings or make_settings(tmp_path)
        remote = make_bare_remote(make_origin(tmp_path / "origin"), tmp_path / "remote.git")
        fake_llm = llm if llm is not None else scripted_llm(dict(PLAN), GOOD_PATCH)
        fake_gh = github if github is not None else fake_github()
        fake_sandbox_ = sandbox or content_based_sandbox(tmp_path / "ws", FIXED_LINE)
        checkpointer = create_checkpointer(settings)

        def session_factory() -> Session:
            return SessionLocal(bind=engine)

        def fake_deps(repository: RunRepository) -> Any:
            workspace, _ = local_workspace(tmp_path / "ws", remote)
            return build_deps(
                repository, workspace, llm=fake_llm, github=fake_gh, sandbox=fake_sandbox_
            )

        deps_factory = (lambda repo: build_node_deps(settings, repo)) if real_deps else fake_deps
        executor = GraphRunExecutor(session_factory, deps_factory, checkpointer)
        app = create_app(
            settings,
            engine=engine,
            executor=executor,
            checkpointer=checkpointer,
            docker_check=lambda: docker_up,
            configure_logs=False,
        )
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        return Api(client, engine, fake_gh, fake_llm)

    yield build
    for client in clients:
        client.__exit__(None, None, None)


# --- GET /health ----------------------------------------------------------------------------


def test_health_reports_everything_ok(make_api: Any) -> None:
    api = make_api()

    response = api.client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "version": __version__,
        "database": "connected",
        "docker": "available",
    }
    assert __version__ == "0.1.0"  # the value API_CONTRACTS.md documents


def test_health_is_degraded_but_up_when_only_docker_is_missing(make_api: Any) -> None:
    api = make_api(docker_up=False)

    response = api.client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["docker"] == "unavailable"
    assert response.json()["database"] == "connected"


def test_health_is_503_when_the_database_cannot_be_reached(make_api: Any, engine: Engine) -> None:
    api = make_api()
    engine.dispose()
    api.client.app.state.session_factory = _broken_session  # type: ignore[attr-defined]

    response = api.client.get("/health")

    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"
    assert response.json()["database"] == "unavailable"


def _broken_session() -> Session:
    raise ConnectionError("database is down")


def test_health_never_crashes_if_the_docker_probe_raises(make_api: Any) -> None:
    api = make_api()

    def boom() -> bool:
        raise RuntimeError("daemon exploded")

    api.client.app.state.docker_check = boom  # type: ignore[attr-defined]

    response = api.client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["docker"] == "unavailable"


# --- POST /api/v1/runs ----------------------------------------------------------------------


def test_submit_returns_202_with_the_documented_body(make_api: Any) -> None:
    api = make_api()

    response = api.client.post(
        "/api/v1/runs", json=api.body(max_retries=5, test_command="pytest -q")
    )

    assert response.status_code == 202
    body = response.json()
    assert list(body) == ["run_id", "status", "repo_url", "issue_number", "created_at"]
    assert body["status"] == "queued"
    assert body["repo_url"] == REPO
    assert body["issue_number"] == 42
    assert __import__("re").match(UUID_PATTERN, body["run_id"])
    assert __import__("re").match(ISO_Z, body["created_at"])


def test_the_run_is_started_in_the_background_and_reaches_the_approval_gate(
    make_api: Any,
) -> None:
    api = make_api()

    created = api.submit()
    detail = api.client.get(f"/api/v1/runs/{created['run_id']}").json()

    assert detail["status"] == "awaiting_approval"
    assert detail["issue_title"] == "paginate() drops the last item"
    assert detail["root_cause"] == "end index subtracts one"
    assert "+    end = start + page_size" in detail["diff_patch"]
    assert detail["test_passed"] is True
    assert detail["pr_url"] is None and detail["branch_name"] is None
    assert api.github.open_pull_request.call_count == 0  # nothing leaves the machine unapproved


def test_submitted_options_are_stored_and_defaults_applied(make_api: Any) -> None:
    api = make_api()

    custom = api.submit(max_retries=7, test_command="pytest -q")
    default = api.submit(issue_number=43)

    detail = api.client.get(f"/api/v1/runs/{custom['run_id']}").json()
    assert detail["max_retries"] == 7
    assert api.client.get(f"/api/v1/runs/{default['run_id']}").json()["max_retries"] == 3
    with SessionLocal(bind=api.engine) as session:
        repository = RunRepository(session)
        assert repository.get_run(custom["run_id"]).test_command == "pytest -q"
        assert repository.get_run(default["run_id"]).test_command == "pytest"


def test_the_repo_url_is_stored_canonically(make_api: Any) -> None:
    api = make_api()

    created = api.submit(repo_url=REPO + ".git")

    assert created["repo_url"] == REPO


@pytest.mark.parametrize(
    "overrides",
    [
        {"repo_url": "file:///etc/passwd"},
        {"repo_url": "ssh://git@github.com/o/r"},
        {"repo_url": "https://evil.com/o/r"},
        {"repo_url": "https://github.com/octocat"},
        {"repo_url": ""},
        {"issue_number": 0},
        {"issue_number": -5},
        {"issue_number": "forty-two"},
        {"issue_number": "42"},
        {"issue_number": True},
        {"issue_number": 42.0},
        {"max_retries": True},
        {"max_retries": "3"},
        {"issue_number": 2**40},
        {"max_retries": 0},
        {"max_retries": 11},
        {"test_command": ""},
        {"test_command": "pytest 'unclosed"},
        {"test_command": "x" * 300},
        {"max_retry": 3},
        {"github_token": "ghp_secret"},
    ],
)
def test_invalid_submissions_get_422_and_nothing_is_stored_or_run(
    make_api: Any, overrides: dict[str, Any]
) -> None:
    api = make_api()

    response = api.client.post("/api/v1/runs", json=api.body(**overrides))

    assert response.status_code == 422
    assert api.run_count() == 0
    assert api.github.fetch_issue.call_count == 0


@pytest.mark.parametrize("missing", ["repo_url", "issue_number"])
def test_missing_required_fields_get_422(make_api: Any, missing: str) -> None:
    api = make_api()
    body = api.body()
    del body[missing]

    response = api.client.post("/api/v1/runs", json=body)

    assert response.status_code == 422
    assert api.run_count() == 0


@pytest.mark.parametrize(
    "request_kwargs",
    [
        {"content": "not json", "headers": {"content-type": "application/json"}},
        {"content": "[]", "headers": {"content-type": "application/json"}},
        {"data": {"repo_url": REPO, "issue_number": "1"}},  # form-encoded, not JSON
        {},
    ],
)
def test_malformed_bodies_get_422(make_api: Any, request_kwargs: dict[str, Any]) -> None:
    api = make_api()

    response = api.client.post("/api/v1/runs", **request_kwargs)

    assert response.status_code == 422
    assert api.run_count() == 0


def test_the_422_response_names_the_invalid_field(make_api: Any) -> None:
    api = make_api()

    response = api.client.post("/api/v1/runs", json=api.body(issue_number=0))

    errors = response.json()["detail"]
    assert any(e["loc"][-1] == "issue_number" for e in errors)


# --- failures are visible, never silent -----------------------------------------------------


def test_a_failed_github_fetch_is_reported_on_the_run(make_api: Any) -> None:
    api = make_api(github=fake_github(GitHubClientError("GitHub request failed (HTTP 404)")))

    created = api.submit()
    detail = api.client.get(f"/api/v1/runs/{created['run_id']}").json()

    assert detail["status"] == "failed"
    assert detail["error_message"] == "fetch_issue failed: GitHub request failed (HTTP 404)"


def test_a_missing_llm_key_fails_the_run_with_an_actionable_message(
    tmp_path: Path, make_api: Any
) -> None:
    settings = make_settings(
        tmp_path, github_token="ghp_realtokenvalue12345", llm_provider="gemini"
    )
    api = make_api(real_deps=True, settings=settings)

    created = api.submit()
    detail = api.client.get(f"/api/v1/runs/{created['run_id']}").json()

    assert detail["status"] == "failed"
    assert "GEMINI_API_KEY is not set" in detail["error_message"]
    events = api.client.get(f"/api/v1/runs/{created['run_id']}/events").json()["events"]
    assert [e["node_name"] for e in events] == ["executor"]
    assert events[0]["event_type"] == "failed"


@pytest.mark.parametrize("token", [None, "", "   ", "ghp_your_token_here"])
def test_a_missing_or_placeholder_github_token_fails_fast_before_any_work(
    tmp_path: Path, make_api: Any, token: str | None
) -> None:
    settings = make_settings(
        tmp_path, github_token=token, gemini_api_key="AIzaRealLookingKey1234567"
    )
    api = make_api(real_deps=True, settings=settings)

    created = api.submit()
    detail = api.client.get(f"/api/v1/runs/{created['run_id']}").json()

    assert detail["status"] == "failed"
    assert "GITHUB_TOKEN is not set" in detail["error_message"]
    assert detail["root_cause"] is None  # nothing was investigated


def test_an_unexpected_crash_is_recorded_without_leaking_the_exception_text(
    make_api: Any, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "ghp_abcdEFGH1234567890"
    github = fake_github()
    github.fetch_issue.side_effect = ZeroDivisionError(f"boom with {secret}")
    api = make_api(github=github)

    with caplog.at_level(logging.ERROR):
        created = api.submit()
    detail = api.client.get(f"/api/v1/runs/{created['run_id']}").json()

    assert detail["status"] == "failed"
    assert detail["error_message"] == "fetch_issue crashed: ZeroDivisionError"
    assert secret not in str(detail)


def test_the_executor_records_a_crash_that_happens_outside_any_node(
    tmp_path: Path, make_api: Any
) -> None:
    api = make_api()
    executor = api.client.app.state.executor  # type: ignore[attr-defined]

    def explode(_repository: RunRepository) -> Any:
        raise RuntimeError("token ghp_abcdEFGH1234567890 in message")

    executor._deps_factory = explode

    created = api.submit()
    detail = api.client.get(f"/api/v1/runs/{created['run_id']}").json()

    assert detail["status"] == "failed"
    assert detail["error_message"] == "Unexpected error: RuntimeError"
    assert "ghp_" not in str(detail)


def test_a_node_failure_message_is_not_overwritten_by_the_executor(make_api: Any) -> None:
    api = make_api(github=fake_github(GitHubClientError("precise reason")))

    created = api.submit()
    events = api.client.get(f"/api/v1/runs/{created['run_id']}/events").json()["events"]

    assert [e["node_name"] for e in events if e["event_type"] == "failed"] == ["fetch_issue"]


# --- GET /api/v1/runs -----------------------------------------------------------------------


def test_list_has_the_documented_shape_and_newest_first(make_api: Any) -> None:
    api = make_api(llm=scripted_llm(*([dict(PLAN), GOOD_PATCH] * 3)))
    ids = []
    for number in (1, 2, 3):
        ids.append(api.submit(issue_number=number)["run_id"])
        time.sleep(0.01)  # distinct created_at timestamps

    response = api.client.get("/api/v1/runs")

    assert response.status_code == 200
    body = response.json()
    assert list(body) == ["items", "total"]
    assert body["total"] == 3
    assert [item["run_id"] for item in body["items"]] == list(reversed(ids))
    assert list(body["items"][0]) == SUMMARY_KEYS
    assert body["items"][0]["status"] == "awaiting_approval"


def test_list_pagination(make_api: Any) -> None:
    api = make_api(llm=scripted_llm(*([dict(PLAN), GOOD_PATCH] * 5)))
    for number in range(1, 6):
        api.submit(issue_number=number)
        time.sleep(0.01)

    first = api.client.get("/api/v1/runs", params={"limit": 2}).json()
    second = api.client.get("/api/v1/runs", params={"limit": 2, "offset": 2}).json()
    last = api.client.get("/api/v1/runs", params={"limit": 2, "offset": 4}).json()
    beyond = api.client.get("/api/v1/runs", params={"offset": 99}).json()

    assert [len(first["items"]), len(second["items"]), len(last["items"])] == [2, 2, 1]
    assert first["total"] == second["total"] == last["total"] == beyond["total"] == 5
    assert beyond["items"] == []
    seen = [i["run_id"] for page in (first, second, last) for i in page["items"]]
    assert len(set(seen)) == 5  # no overlap, nothing skipped


def test_list_status_filter(make_api: Any) -> None:
    api = make_api(llm=scripted_llm(dict(PLAN), GOOD_PATCH), github=fake_github())
    waiting = api.submit(issue_number=1)["run_id"]
    api.github.fetch_issue.side_effect = GitHubClientError("nope")
    failed = api.submit(issue_number=2)["run_id"]

    only_waiting = api.client.get("/api/v1/runs", params={"status": "awaiting_approval"}).json()
    only_failed = api.client.get("/api/v1/runs", params={"status": "failed"}).json()
    none_queued = api.client.get("/api/v1/runs", params={"status": "queued"}).json()

    assert [i["run_id"] for i in only_waiting["items"]] == [waiting]
    assert [i["run_id"] for i in only_failed["items"]] == [failed]
    assert only_failed["total"] == 1
    assert none_queued == {"items": [], "total": 0}


def test_list_is_empty_when_there_are_no_runs(make_api: Any) -> None:
    api = make_api()

    assert api.client.get("/api/v1/runs").json() == {"items": [], "total": 0}


@pytest.mark.parametrize(
    "params",
    [
        {"status": "bogus"},
        {"limit": 0},
        {"limit": 101},
        {"limit": -1},
        {"limit": "ten"},
        {"offset": -1},
        {"offset": "x"},
    ],
)
def test_list_rejects_invalid_query_parameters_with_422(
    make_api: Any, params: dict[str, Any]
) -> None:
    api = make_api()

    assert api.client.get("/api/v1/runs", params=params).status_code == 422


def test_list_accepts_the_documented_limits(make_api: Any) -> None:
    api = make_api()

    assert api.client.get("/api/v1/runs", params={"limit": 1}).status_code == 200
    assert api.client.get("/api/v1/runs", params={"limit": 100}).status_code == 200


# --- GET /api/v1/runs/{run_id} --------------------------------------------------------------


def test_detail_has_exactly_the_documented_fields(make_api: Any) -> None:
    api = make_api()
    created = api.submit()

    response = api.client.get(f"/api/v1/runs/{created['run_id']}")

    assert response.status_code == 200
    body = response.json()
    assert list(body) == DETAIL_KEYS
    assert body["run_id"] == created["run_id"]
    assert body["repo_url"] == REPO and body["issue_number"] == 42
    assert body["max_retries"] == 3 and body["retry_count"] == 0
    assert __import__("re").match(ISO_Z, body["created_at"])
    assert __import__("re").match(ISO_Z, body["updated_at"])
    assert body["updated_at"] >= body["created_at"]


def test_detail_404_for_an_unknown_run(make_api: Any) -> None:
    api = make_api()

    response = api.client.get("/api/v1/runs/00000000-0000-0000-0000-000000000000")

    assert response.status_code == 404
    assert "not found" in response.json()["detail"].lower()


@pytest.mark.parametrize("run_id", ["abc", "../etc/passwd", "1; DROP TABLE solve_runs", "x" * 64])
def test_detail_404_for_ids_that_are_not_runs_and_the_database_survives(
    make_api: Any, run_id: str
) -> None:
    api = make_api()
    api.submit()

    response = api.client.get(f"/api/v1/runs/{run_id.replace('/', '%2F')}")

    assert response.status_code in (404, 422)
    assert api.run_count() == 1


def test_detail_rejects_absurdly_long_ids_with_422(make_api: Any) -> None:
    api = make_api()

    assert api.client.get("/api/v1/runs/" + "x" * 65).status_code == 422


# --- GET /api/v1/runs/{run_id}/events -------------------------------------------------------


def test_events_have_the_documented_shape_in_chronological_order(make_api: Any) -> None:
    api = make_api()
    created = api.submit()

    response = api.client.get(f"/api/v1/runs/{created['run_id']}/events")

    assert response.status_code == 200
    body = response.json()
    assert list(body) == ["run_id", "events"]
    assert body["run_id"] == created["run_id"]
    first = body["events"][0]
    assert list(first) == ["id", "node_name", "event_type", "message", "created_at"]
    assert __import__("re").match(ISO_Z, first["created_at"])
    ids = [e["id"] for e in body["events"]]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)
    pairs = [(e["node_name"], e["event_type"]) for e in body["events"]]
    assert pairs[0] == ("fetch_issue", "started")
    assert ("fetch_issue", "completed") in pairs
    assert pairs[-1] == ("await_human_approval", "interrupted")


def test_events_describe_each_step_of_the_run(make_api: Any) -> None:
    api = make_api()
    created = api.submit()

    events = api.client.get(f"/api/v1/runs/{created['run_id']}/events").json()["events"]

    completed = {e["node_name"]: e["message"] for e in events if e["event_type"] == "completed"}
    assert completed["fetch_issue"] == "Fetched issue #42 with 1 comments"
    assert completed["explore_repo"].startswith("Cloned repository")
    assert completed["run_tests_in_sandbox"].startswith("Tests passed")


def test_events_404_for_an_unknown_run(make_api: Any) -> None:
    api = make_api()

    assert api.client.get("/api/v1/runs/nope/events").status_code == 404


def test_events_of_one_run_do_not_include_another_runs_events(make_api: Any) -> None:
    api = make_api(llm=scripted_llm(*([dict(PLAN), GOOD_PATCH] * 2)))
    first = api.submit(issue_number=1)["run_id"]
    second = api.submit(issue_number=2)["run_id"]

    first_events = api.client.get(f"/api/v1/runs/{first}/events").json()["events"]
    second_events = api.client.get(f"/api/v1/runs/{second}/events").json()["events"]

    assert {e["id"] for e in first_events}.isdisjoint({e["id"] for e in second_events})
    assert len(first_events) == len(second_events)


# --- the API does not leak secrets ----------------------------------------------------------


def test_secrets_in_issue_text_never_appear_in_any_response(make_api: Any) -> None:
    from node_support import issue_context

    secret = "ghp_abcdEFGH1234567890"
    github = fake_github(issue_context(title=f"auth {secret}", body=f"token {secret}"))
    api = make_api(github=github)

    created = api.submit()
    run_id = created["run_id"]
    everything = " ".join(
        api.client.get(url).text
        for url in (f"/api/v1/runs/{run_id}", f"/api/v1/runs/{run_id}/events", "/api/v1/runs")
    )

    assert secret not in everything


# --- OpenAPI --------------------------------------------------------------------------------


def test_the_openapi_document_lists_the_contract_endpoints(make_api: Any) -> None:
    api = make_api()

    schema = api.client.get("/openapi.json").json()

    operations = {(m.upper(), p) for p, item in schema["paths"].items() for m in item}
    assert operations == {
        ("GET", "/health"),
        ("POST", "/api/v1/runs"),
        ("GET", "/api/v1/runs"),
        ("GET", "/api/v1/runs/{run_id}"),
        ("GET", "/api/v1/runs/{run_id}/events"),
    }
    assert schema["info"]["version"] == __version__
    assert schema["paths"]["/api/v1/runs"]["post"]["responses"].keys() >= {"202", "422"}


def test_swagger_ui_is_served_for_manual_use(make_api: Any) -> None:
    api = make_api()

    response = api.client.get("/docs")

    assert response.status_code == 200
    assert "swagger" in response.text.lower()


def test_approval_and_cancel_endpoints_do_not_exist_yet(make_api: Any) -> None:
    api = make_api()
    created = api.submit()

    approve = api.client.post(f"/api/v1/runs/{created['run_id']}/approve", json={"approved": True})
    cancel = api.client.post(f"/api/v1/runs/{created['run_id']}/cancel")

    assert approve.status_code in (404, 405)  # TASK-016 adds these
    assert cancel.status_code in (404, 405)
