"""The hardening seen from outside: headers on real responses, the docs switch, restart cleanup."""

import logging
from pathlib import Path
from typing import Any

import pytest

from api_support import REPO, make_settings
from auth_support import WEB_ORIGIN, github_settings, install_fake_github, sign_in, web_client
from issue_solver.api.main import RESTART_MESSAGE
from issue_solver.db.models import RunStatus

BODY = {"repo_url": REPO, "issue_number": 42}
PROTECTIVE = (
    "x-content-type-options",
    "x-frame-options",
    "referrer-policy",
    "content-security-policy",
)


class TestHeadersOnRealResponses:
    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("GET", "/health"),
            ("GET", "/api/v1/runs"),
            ("GET", "/api/v1/runs/not-a-real-run"),  # a 404
            ("GET", "/nowhere"),  # no route at all
            ("GET", "/auth/me"),
            ("POST", "/api/v1/runs"),  # a 422: no body
        ],
    )
    def test_every_kind_of_answer_carries_them(self, make_api: Any, method: str, path: str) -> None:
        api = make_api()
        response = api.client.request(method, path)
        for name in PROTECTIVE:
            assert name in response.headers, f"{method} {path}: {name}"
        assert response.headers["cache-control"] == "no-store"

    def test_a_refusal_for_not_being_signed_in_has_them_too(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api = make_api(settings=github_settings(tmp_path))
        response = api.client.get("/api/v1/runs")
        assert response.status_code == 401
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == "no-store"

    def test_a_redirect_has_them_too(self, make_api: Any, tmp_path: Path) -> None:
        api = make_api(settings=github_settings(tmp_path))
        install_fake_github(api.client, "alice")
        response = api.client.get("/auth/login", follow_redirects=False)
        assert response.status_code == 302
        assert response.headers["x-frame-options"] == "DENY"

    def test_the_interactive_docs_still_work_and_are_not_locked_out_of_their_scripts(
        self, make_api: Any
    ) -> None:
        api = make_api()
        page = api.client.get("/docs")
        assert page.status_code == 200
        assert page.headers["content-security-policy"] == "frame-ancestors 'none'"
        spec = api.client.get("/openapi.json")
        assert spec.status_code == 200
        assert spec.headers["x-content-type-options"] == "nosniff"

    def test_hsts_appears_only_when_the_api_is_reached_over_https(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        plain = make_api(settings=github_settings(tmp_path))
        assert "strict-transport-security" not in plain.client.get("/health").headers

    def test_hsts_is_sent_over_https(self, make_api: Any, tmp_path: Path) -> None:
        settings = github_settings(
            tmp_path,
            oauth_redirect_url="https://api.example.com/auth/callback",
            web_app_url="https://app.example.com",
            cors_allowed_origins="https://app.example.com",
        )
        api = make_api(settings=settings)
        header = api.client.get("/health").headers["strict-transport-security"]
        assert header == "max-age=31536000"

    def test_a_cross_origin_page_can_read_why_it_was_refused(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        """CORS must wrap the refusals, or a browser shows a blank network error instead."""
        api = make_api(settings=github_settings(tmp_path, max_request_bytes=200))
        install_fake_github(api.client, "alice")
        api.client.headers["Origin"] = WEB_ORIGIN
        sign_in(api.client, "alice")
        response = api.client.post(
            "/api/v1/runs", content=b"x" * 500, headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 413
        assert response.headers["access-control-allow-origin"] == WEB_ORIGIN
        assert response.headers["x-content-type-options"] == "nosniff"


class TestRequestSizeOnTheRealApp:
    def test_a_normal_request_is_far_below_the_limit(self, make_api: Any) -> None:
        api = make_api()
        assert api.client.post("/api/v1/runs", json=BODY).status_code == 202

    def test_a_huge_body_is_refused_and_creates_nothing(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api = make_api(settings=make_settings(tmp_path, max_request_bytes=1_000))
        response = api.client.post(
            "/api/v1/runs",
            content=b'{"repo_url": "' + b"x" * 5_000 + b'"}',
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 413
        assert "too large" in response.json()["detail"]
        assert api.run_count() == 0

    def test_a_body_sent_in_chunks_is_cut_off_too(self, make_api: Any, tmp_path: Path) -> None:
        api = make_api(settings=make_settings(tmp_path, max_request_bytes=1_000))

        def chunks() -> Any:
            for _ in range(100):
                yield b"x" * 100

        response = api.client.post(
            "/api/v1/runs", content=chunks(), headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 413
        assert api.run_count() == 0

    def test_the_approval_comment_limit_fits_inside_the_default(self, make_api: Any) -> None:
        """The largest legitimate decision (a 2000 character comment) must not trip the guard."""
        from api_support import APPROVE

        api = make_api()
        run_id = api.submit()["run_id"]
        body = {**APPROVE, "comment": "x" * 2_000}
        response = api.client.post(f"/api/v1/runs/{run_id}/approve", json=body)
        assert response.status_code != 413


class TestApiDocsSwitch:
    @pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
    def test_turned_off_the_documentation_is_gone(
        self, make_api: Any, tmp_path: Path, path: str
    ) -> None:
        api = make_api(settings=make_settings(tmp_path, api_docs_enabled=False))
        assert api.client.get(path).status_code == 404

    def test_turned_off_the_api_itself_still_works(self, make_api: Any, tmp_path: Path) -> None:
        api = make_api(settings=make_settings(tmp_path, api_docs_enabled=False))
        assert api.client.get("/health").status_code == 200
        assert api.client.post("/api/v1/runs", json=BODY).status_code == 202

    @pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
    def test_on_by_default(self, make_api: Any, path: str) -> None:
        assert make_api().client.get(path).status_code == 200


class TestRunsCutOffByARestart:
    def test_runs_that_were_working_are_marked_failed_when_the_server_starts(
        self, make_api: Any
    ) -> None:
        first = make_api()
        repository = first.repository()
        queued = repository.create_run(REPO, 1).id
        running = repository.create_run(REPO, 2).id
        repository.update_run(running, status=RunStatus.RUNNING)

        second = make_api()  # the server starts again

        for run_id in (queued, running):
            detail = second.detail(run_id)
            assert detail["status"] == "failed"
            assert detail["error_message"] == RESTART_MESSAGE
            assert any(e["message"] == RESTART_MESSAGE for e in second.events(run_id))

    @pytest.mark.parametrize(
        "status",
        [
            RunStatus.AWAITING_APPROVAL,
            RunStatus.COMPLETED,
            RunStatus.REJECTED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
        ],
    )
    def test_every_other_run_is_left_exactly_as_it_was(
        self, make_api: Any, status: RunStatus
    ) -> None:
        first = make_api()
        repository = first.repository()
        run_id = repository.create_run(REPO, 3).id
        repository.update_run(run_id, status=status)

        second = make_api()

        assert second.detail(run_id)["status"] == status.value
        assert second.detail(run_id)["error_message"] is None

    def test_a_failed_run_frees_its_place_in_the_quota(self, make_api: Any, tmp_path: Path) -> None:
        settings = github_settings(
            tmp_path,
            max_active_runs_per_user=1,
            max_active_runs_total=0,
            max_runs_per_user_per_day=0,
        )
        first = make_api(settings=settings)
        install_fake_github(first.client, "alice")
        first.client.headers["Origin"] = WEB_ORIGIN
        sign_in(first.client, "alice")
        run_id = first.client.post("/api/v1/runs", json=BODY).json()["run_id"]
        first.repository().update_run(run_id, status=RunStatus.RUNNING)
        assert first.client.post("/api/v1/runs", json=BODY).status_code == 429

        second = make_api(settings=settings)  # restart: that run died with the old process
        install_fake_github(second.client, "alice")
        second.client.headers["Origin"] = WEB_ORIGIN
        sign_in(second.client, "alice")

        assert second.client.post("/api/v1/runs", json=BODY).status_code == 202

    def test_starting_with_no_schema_is_survived(self, tmp_path: Path) -> None:
        """A server started before the migrations ran must still come up (and say so in /health)."""
        from fastapi.testclient import TestClient

        from issue_solver.api.main import create_app
        from issue_solver.db.session import create_db_engine

        engine = create_db_engine(f"sqlite:///{tmp_path / 'empty.db'}")  # no tables at all
        settings = make_settings(tmp_path)
        app = create_app(settings, engine=engine, docker_check=lambda: True, configure_logs=False)
        with TestClient(app) as client:
            assert client.get("/health").json()["database"] in {"connected", "unavailable"}
        engine.dispose()


class TestStartupWarnings:
    def test_install_phase_with_sign_in_is_called_out(
        self, make_api: Any, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            make_api(settings=github_settings(tmp_path, sandbox_setup_enabled=True))
        assert any("SANDBOX_SETUP_ENABLED is on while people sign in" in m for m in caplog.messages)

    def test_install_phase_alone_in_local_mode_is_not_a_warning(
        self, make_api: Any, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            make_api(settings=make_settings(tmp_path, sandbox_setup_enabled=True))
        assert not any("SANDBOX_SETUP_ENABLED" in m for m in caplog.messages)

    def test_an_open_server_says_so(
        self, make_api: Any, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            make_api(settings=github_settings(tmp_path))
        assert any("any GitHub account may sign in" in m for m in caplog.messages)

    def test_a_list_means_no_such_warning(
        self, make_api: Any, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            make_api(settings=github_settings(tmp_path, allowed_github_users="alice"))
        assert not any("any GitHub account" in m for m in caplog.messages)

    def test_an_allowlist_that_does_nothing_is_noticed(
        self, make_api: Any, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            make_api(settings=make_settings(tmp_path, allowed_github_users="alice"))
        assert any("has no effect" in m for m in caplog.messages)


def test_two_apps_do_not_share_their_limits(make_api: Any, tmp_path: Path) -> None:
    """Counters belong to one running app, never to the module (tests, and workers, stay apart)."""
    first = make_api(settings=github_settings(tmp_path, rate_limit_auth_per_minute=1))
    second = make_api(settings=github_settings(tmp_path, rate_limit_auth_per_minute=1))
    assert first.client.app.state.limits is not second.client.app.state.limits  # type: ignore[attr-defined]
    assert web_client(first.client).get("/auth/login", follow_redirects=False).status_code != 429
    assert web_client(second.client).get("/auth/login", follow_redirects=False).status_code != 429
