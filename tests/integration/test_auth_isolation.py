"""Who may see and change which run, plus CSRF, CORS and who a run acts as."""

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select

from api_support import REPO
from auth_support import (
    API_ORIGIN,
    WEB_ORIGIN,
    github_settings,
    install_fake_github,
    sign_in,
    web_client,
)
from issue_solver.db.models import HumanApproval, SolveRun, User
from issue_solver.db.session import SessionLocal

BODY = {"repo_url": REPO, "issue_number": 42}
APPROVE = {"approved": True, "reviewer": "ignored"}


@pytest.fixture
def two_users(make_api: Any, tmp_path: Path) -> Any:
    """Alice and Bob, each in their own browser, against one running app."""
    api = make_api(settings=github_settings(tmp_path))
    install_fake_github(api.client, "alice", "bob")
    alice = api.client
    alice.headers["Origin"] = WEB_ORIGIN
    bob = web_client(alice)
    sign_in(alice, "alice")
    sign_in(bob, "bob")
    return api, alice, bob


def submit(browser: Any, **overrides: Any) -> str:
    response = browser.post("/api/v1/runs", json={**BODY, **overrides})
    assert response.status_code == 202, response.text
    return str(response.json()["run_id"])


def database(api: Any, model: Any) -> list[Any]:
    with SessionLocal(bind=api.engine) as session:
        return list(session.scalars(select(model)))


def user_id(api: Any, login: str) -> str:
    return next(u.id for u in database(api, User) if u.login == login)


def not_found(run_id: str) -> dict[str, str]:
    return {"detail": f"Run not found: {run_id}"}


class TestNotSignedIn:
    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("GET", "/api/v1/runs"),
            ("POST", "/api/v1/runs"),
            ("GET", f"/api/v1/runs/{uuid4()}"),
            ("GET", f"/api/v1/runs/{uuid4()}/events"),
            ("POST", f"/api/v1/runs/{uuid4()}/approve"),
            ("POST", f"/api/v1/runs/{uuid4()}/cancel"),
        ],
    )
    def test_every_run_endpoint_asks_you_to_sign_in(
        self, make_api: Any, tmp_path: Path, method: str, path: str
    ) -> None:
        api = make_api(settings=github_settings(tmp_path))
        api.client.headers["Origin"] = WEB_ORIGIN
        response = api.client.request(method, path, json=BODY if method == "POST" else None)
        assert response.status_code == 401
        assert response.json() == {"detail": "Not signed in"}

    def test_nothing_is_created_by_a_refused_submit(self, make_api: Any, tmp_path: Path) -> None:
        api = make_api(settings=github_settings(tmp_path))
        api.client.headers["Origin"] = WEB_ORIGIN
        api.client.post("/api/v1/runs", json=BODY)
        assert database(api, SolveRun) == []

    def test_the_health_check_stays_public(self, make_api: Any, tmp_path: Path) -> None:
        api = make_api(settings=github_settings(tmp_path))
        assert api.client.get("/health").status_code == 200

    def test_a_foreign_session_cookie_is_not_a_login(self, two_users: Any) -> None:
        api, alice, _ = two_users
        stranger = web_client(alice)
        stranger.cookies.set("issue_solver_session", "x" * 43)
        assert stranger.get("/api/v1/runs").status_code == 401


class TestRunsBelongToTheirOwner:
    def test_a_run_is_stored_under_the_user_who_submitted_it(self, two_users: Any) -> None:
        api, alice, bob = two_users
        run_id = submit(alice)
        (run,) = database(api, SolveRun)
        users = {u.id: u.login for u in database(api, User)}
        assert run.id == run_id
        assert users[run.user_id] == "alice"

    def test_the_owner_can_use_every_endpoint(self, two_users: Any) -> None:
        _, alice, _ = two_users
        run_id = submit(alice)
        assert alice.get(f"/api/v1/runs/{run_id}").status_code == 200
        assert alice.get(f"/api/v1/runs/{run_id}/events").status_code == 200
        assert [r["run_id"] for r in alice.get("/api/v1/runs").json()["items"]] == [run_id]

    def test_someone_else_cannot_read_a_run(self, two_users: Any) -> None:
        _, alice, bob = two_users
        run_id = submit(alice)
        assert bob.get(f"/api/v1/runs/{run_id}").status_code == 404
        assert bob.get(f"/api/v1/runs/{run_id}/events").status_code == 404

    def test_a_foreign_run_looks_exactly_like_a_missing_one(self, two_users: Any) -> None:
        _, alice, bob = two_users
        run_id = submit(alice)
        missing = str(uuid4())
        foreign_answer = bob.get(f"/api/v1/runs/{run_id}")
        missing_answer = bob.get(f"/api/v1/runs/{missing}")
        assert foreign_answer.status_code == missing_answer.status_code == 404
        assert foreign_answer.json() == not_found(run_id)
        assert missing_answer.json() == not_found(missing)  # same shape: nothing reveals it exists

    def test_someone_else_cannot_approve_a_run_and_nothing_happens(self, two_users: Any) -> None:
        api, alice, bob = two_users
        run_id = submit(alice)

        response = bob.post(f"/api/v1/runs/{run_id}/approve", json=APPROVE)

        assert response.status_code == 404
        assert alice.get(f"/api/v1/runs/{run_id}").json()["status"] == "awaiting_approval"
        assert database(api, HumanApproval) == []
        api.github.open_pull_request.assert_not_called()

    def test_someone_else_cannot_reject_a_run_either(self, two_users: Any) -> None:
        api, alice, bob = two_users
        run_id = submit(alice)
        response = bob.post(
            f"/api/v1/runs/{run_id}/approve", json={"approved": False, "reviewer": "bob"}
        )
        assert response.status_code == 404
        assert alice.get(f"/api/v1/runs/{run_id}").json()["status"] == "awaiting_approval"

    def test_someone_else_cannot_cancel_a_run(self, two_users: Any) -> None:
        api, alice, bob = two_users
        run = api.repository().create_run(REPO, 7, user_id=user_id(api, "alice"))
        assert bob.post(f"/api/v1/runs/{run.id}/cancel").status_code == 404
        assert api.repository().get_run(run.id, refresh=True).status == "queued"

    def test_each_user_lists_only_their_own_runs(self, two_users: Any) -> None:
        _, alice, bob = two_users
        a1, a2 = submit(alice), submit(alice, issue_number=43)
        b1 = submit(bob, issue_number=44)

        mine = alice.get("/api/v1/runs").json()
        theirs = bob.get("/api/v1/runs").json()

        assert mine["total"] == 2 and {r["run_id"] for r in mine["items"]} == {a1, a2}
        assert theirs["total"] == 1 and [r["run_id"] for r in theirs["items"]] == [b1]

    def test_listing_filters_and_paging_do_not_leak_other_users_runs(self, two_users: Any) -> None:
        _, alice, bob = two_users
        for number in (1, 2, 3):
            submit(alice, issue_number=number)
        assert bob.get("/api/v1/runs", params={"status": "awaiting_approval"}).json() == {
            "items": [],
            "total": 0,
        }
        assert bob.get("/api/v1/runs", params={"limit": 100, "offset": 0}).json()["total"] == 0
        page = alice.get("/api/v1/runs", params={"limit": 2, "offset": 2}).json()
        assert page["total"] == 3 and len(page["items"]) == 1

    def test_a_user_with_no_runs_sees_an_empty_list(self, two_users: Any) -> None:
        _, _, bob = two_users
        assert bob.get("/api/v1/runs").json() == {"items": [], "total": 0}

    def test_a_run_without_an_owner_is_hidden_from_everyone(self, two_users: Any) -> None:
        api, alice, bob = two_users
        orphan = api.repository().create_run(REPO, 9)  # as left over from local mode
        for browser in (alice, bob):
            assert browser.get(f"/api/v1/runs/{orphan.id}").status_code == 404
            assert browser.get("/api/v1/runs").json()["total"] == 0

    def test_the_owner_still_does_the_whole_job(self, two_users: Any) -> None:
        api, alice, _ = two_users
        run_id = submit(alice)
        response = alice.post(f"/api/v1/runs/{run_id}/approve", json=APPROVE)
        assert response.status_code == 200
        assert response.json()["status"] == "completed"

    def test_the_owner_can_cancel(self, two_users: Any) -> None:
        api, alice, _ = two_users
        run = api.repository().create_run(REPO, 8, user_id=user_id(api, "alice"))
        assert alice.post(f"/api/v1/runs/{run.id}/cancel").status_code == 200


class TestTheReviewerIsWhoIsSignedIn:
    def test_a_name_in_the_request_is_ignored(self, two_users: Any) -> None:
        api, alice, _ = two_users
        run_id = submit(alice)
        alice.post(f"/api/v1/runs/{run_id}/approve", json={"approved": True, "reviewer": "mallory"})
        (approval,) = database(api, HumanApproval)
        assert approval.reviewer == "alice"

    def test_the_same_goes_for_a_rejection(self, two_users: Any) -> None:
        api, _, bob = two_users
        run_id = submit(bob)
        response = bob.post(
            f"/api/v1/runs/{run_id}/approve", json={"approved": False, "reviewer": "alice"}
        )
        assert response.status_code == 200
        (approval,) = database(api, HumanApproval)
        assert (approval.reviewer, approval.approved) == ("bob", False)

    def test_a_reviewer_name_is_still_required_so_existing_clients_keep_working(
        self, two_users: Any
    ) -> None:
        _, alice, _ = two_users
        run_id = submit(alice)
        assert (
            alice.post(f"/api/v1/runs/{run_id}/approve", json={"approved": True}).status_code == 422
        )


class TestRunsActAsTheirOwner:
    def test_the_executor_is_told_whose_run_it_is(self, two_users: Any) -> None:
        api, alice, bob = two_users
        executor = api.client.app.state.executor
        original = executor._deps_factory
        seen: list[tuple[str, str | None]] = []

        def recording(repository: Any, user_id: str | None = None) -> Any:
            seen.append(("deps", user_id))
            return original(repository, user_id)

        executor._deps_factory = recording
        run_id = submit(alice)
        alice.post(f"/api/v1/runs/{run_id}/approve", json=APPROVE)

        owner = user_id(api, "alice")
        assert seen and all(who == owner for _, who in seen)  # starting and resuming
        assert len(seen) >= 2

    def test_two_users_runs_get_their_own_identity(self, two_users: Any) -> None:
        api, alice, bob = two_users
        executor = api.client.app.state.executor
        original = executor._deps_factory
        seen: list[str | None] = []

        def recording(repository: Any, user_id: str | None = None) -> Any:
            seen.append(user_id)
            return original(repository, user_id)

        executor._deps_factory = recording
        submit(alice)
        submit(bob, issue_number=44)
        assert seen == [user_id(api, "alice"), user_id(api, "bob")]


class TestCrossSiteRequests:
    @pytest.fixture
    def signed_in(self, two_users: Any) -> Any:
        api, alice, _ = two_users
        return api, alice

    def post(self, browser: Any, origin: str | None, path: str = "/api/v1/runs") -> Any:
        headers = {} if origin is None else {"Origin": origin}
        browser.headers.pop("Origin", None)
        return browser.post(path, json=BODY, headers=headers)

    @pytest.mark.parametrize(
        "origin",
        [
            None,
            "null",
            "https://evil.example",
            "http://localhost:5174",
            "http://localhost:5173.evil.example",
            "https://localhost:5173",
            "http://LOCALHOST:5173",
            "http://localhost:5173/",
            "*",
        ],
    )
    def test_a_post_that_did_not_come_from_the_web_app_is_refused(
        self, signed_in: Any, origin: str | None
    ) -> None:
        api, alice = signed_in
        response = self.post(alice, origin)
        assert response.status_code == 403
        assert database(api, SolveRun) == []  # and nothing was started

    @pytest.mark.parametrize("origin", [WEB_ORIGIN, API_ORIGIN])
    def test_a_post_from_the_web_app_or_the_apis_own_pages_goes_through(
        self, signed_in: Any, origin: str
    ) -> None:
        _, alice = signed_in
        assert self.post(alice, origin).status_code == 202

    @pytest.mark.parametrize(
        "path",
        [f"/api/v1/runs/{uuid4()}/approve", f"/api/v1/runs/{uuid4()}/cancel", "/auth/logout"],
    )
    def test_every_state_changing_endpoint_is_guarded(self, signed_in: Any, path: str) -> None:
        _, alice = signed_in
        assert self.post(alice, "https://evil.example", path).status_code == 403
        assert self.post(alice, None, path).status_code == 403

    def test_a_forged_html_form_is_refused(self, signed_in: Any) -> None:
        _, alice = signed_in
        alice.headers.pop("Origin", None)
        response = alice.post(
            "/api/v1/runs",
            content="repo_url=x&issue_number=1",
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "https://evil.example",
            },
        )
        assert response.status_code == 403

    def test_reading_needs_no_origin(self, signed_in: Any) -> None:
        _, alice = signed_in
        alice.headers.pop("Origin", None)
        assert alice.get("/api/v1/runs").status_code == 200

    def test_the_guard_comes_before_the_lookup_so_it_reveals_nothing(self, signed_in: Any) -> None:
        _, alice = signed_in
        response = self.post(alice, "https://evil.example", f"/api/v1/runs/{uuid4()}/approve")
        assert response.status_code == 403
        assert "Run not found" not in response.text

    def test_local_mode_does_not_need_an_origin(self, make_api: Any) -> None:
        api = make_api()
        api.client.headers.pop("Origin", None)
        assert api.client.post("/api/v1/runs", json=BODY).status_code == 202


class TestCorsWithSignIn:
    def test_cookies_are_allowed_across_origins_only_for_the_named_web_app(
        self, two_users: Any
    ) -> None:
        _, alice, _ = two_users
        allowed = alice.get("/auth/me", headers={"Origin": WEB_ORIGIN})
        assert allowed.headers["access-control-allow-origin"] == WEB_ORIGIN
        assert allowed.headers["access-control-allow-credentials"] == "true"

    def test_another_site_gets_no_permission_to_read_the_answer(self, two_users: Any) -> None:
        _, alice, _ = two_users
        other = alice.get("/auth/me", headers={"Origin": "https://evil.example"})
        # A browser only lets a page read the answer when the server names that page's origin.
        # (The library also adds "allow-credentials", which on its own grants nothing.)
        assert "access-control-allow-origin" not in other.headers

    def test_a_preflight_from_the_web_app_is_accepted_with_credentials(
        self, two_users: Any
    ) -> None:
        _, alice, _ = two_users
        response = alice.options(
            "/api/v1/runs",
            headers={
                "Origin": WEB_ORIGIN,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert response.status_code == 200
        assert response.headers["access-control-allow-credentials"] == "true"

    def test_the_wildcard_is_never_used(self, two_users: Any) -> None:
        _, alice, _ = two_users
        assert (
            alice.get("/auth/me", headers={"Origin": WEB_ORIGIN}).headers[
                "access-control-allow-origin"
            ]
            != "*"
        )

    def test_in_local_mode_the_origin_list_is_still_the_only_gate(self, make_api: Any) -> None:
        api = make_api()
        named = api.client.get("/api/v1/runs", headers={"Origin": "http://localhost:5173"})
        other = api.client.get("/api/v1/runs", headers={"Origin": "https://evil.example"})
        assert named.headers["access-control-allow-origin"] == "http://localhost:5173"
        assert named.headers["access-control-allow-origin"] != "*"
        assert "access-control-allow-origin" not in other.headers
