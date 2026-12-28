"""Rate limits, run quotas and the allowlist, through the running app (TASK-023).

Two browsers (Alice and Bob) against one server in ``github`` mode, GitHub faked. Limits are tuned
small in each test so the boundary is reached in a few requests.
"""

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, update

from api_support import REPO, make_settings
from auth_support import (
    WEB_ORIGIN,
    github_settings,
    install_fake_github,
    sign_in,
    start_login,
    web_client,
)
from issue_solver.db.models import RunStatus, SolveRun, User
from issue_solver.db.session import SessionLocal

BODY = {"repo_url": REPO, "issue_number": 42}


def build(make_api: Any, tmp_path: Path, *codes: str, **settings: Any) -> tuple[Any, list[Any]]:
    """An app in github mode with one signed-in browser per account name."""
    api = make_api(settings=github_settings(tmp_path, **settings))
    install_fake_github(api.client, *codes)
    api.client.headers["Origin"] = WEB_ORIGIN
    browsers = [api.client] + [web_client(api.client) for _ in codes[1:]]
    for browser, code in zip(browsers, codes, strict=True):
        sign_in(browser, code)
    return api, browsers


def mark_all(api: Any, status: RunStatus, *, owner: str | None = None) -> None:
    """Put every run (or one account's runs) into ``status``, as if the agent had got that far."""
    with SessionLocal(bind=api.engine) as session:
        statement = update(SolveRun).values(status=status.value)
        if owner:
            user = session.scalar(select(User).where(User.login == owner))
            assert user is not None
            statement = statement.where(SolveRun.user_id == user.id)
        session.execute(statement)
        session.commit()


def age_runs(api: Any, by: timedelta) -> None:
    """Make every run look as if it had been created ``by`` ago."""
    with SessionLocal(bind=api.engine) as session:
        for run in session.scalars(select(SolveRun)):
            run.created_at = datetime.now(UTC) - by
        session.commit()


def post(browser: Any) -> Any:
    return browser.post("/api/v1/runs", json=BODY)


class TestRunsInProgress:
    def test_the_limit_is_reached_and_explained(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice", max_active_runs_per_user=2)
        for _ in range(2):
            assert post(alice).status_code == 202
            mark_all(api, RunStatus.RUNNING)  # the agent is working on it

        refused = post(alice)

        assert refused.status_code == 429
        detail = refused.json()["detail"]
        assert "2 runs in progress" in detail
        assert "limit (2)" in detail
        assert "cancel" in detail.lower()
        assert api.run_count() == 2  # nothing was created by the refused request

    def test_queued_runs_count_too(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice", max_active_runs_per_user=1)
        assert post(alice).status_code == 202
        mark_all(api, RunStatus.QUEUED)
        assert post(alice).status_code == 429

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
    def test_a_run_that_is_not_using_the_server_does_not_count(
        self, make_api: Any, tmp_path: Path, status: RunStatus
    ) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice", max_active_runs_per_user=1)
        assert post(alice).status_code == 202
        mark_all(api, status)
        assert post(alice).status_code == 202

    def test_finishing_a_run_frees_a_place(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice", max_active_runs_per_user=1)
        post(alice)
        mark_all(api, RunStatus.RUNNING)
        assert post(alice).status_code == 429
        mark_all(api, RunStatus.COMPLETED)
        assert post(alice).status_code == 202

    def test_cancelling_a_run_frees_a_place(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice", max_active_runs_per_user=1)
        run_id = post(alice).json()["run_id"]
        mark_all(api, RunStatus.RUNNING)
        assert post(alice).status_code == 429
        assert alice.post(f"/api/v1/runs/{run_id}/cancel").status_code == 200
        assert post(alice).status_code == 202

    def test_one_users_runs_do_not_use_up_another_users_places(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (alice, bob) = build(
            make_api, tmp_path, "alice", "bob", max_active_runs_per_user=1, max_active_runs_total=0
        )
        post(alice)
        mark_all(api, RunStatus.RUNNING, owner="alice")
        assert post(alice).status_code == 429
        assert post(bob).status_code == 202

    def test_zero_switches_the_limit_off(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(
            make_api,
            tmp_path,
            "alice",
            max_active_runs_per_user=0,
            max_active_runs_total=0,
            max_runs_per_user_per_day=0,
        )
        for _ in range(6):
            assert post(alice).status_code == 202
            mark_all(api, RunStatus.RUNNING)


class TestRunsPerDay:
    def test_the_daily_limit_is_reached_and_says_when_to_come_back(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (alice,) = build(
            make_api,
            tmp_path,
            "alice",
            max_runs_per_user_per_day=2,
            max_active_runs_per_user=0,
            max_active_runs_total=0,
        )
        post(alice)
        post(alice)
        age_runs(api, timedelta(hours=20))  # both were started 20 hours ago

        refused = post(alice)

        assert refused.status_code == 429
        assert "2 runs in the last 24 hours" in refused.json()["detail"]
        wait = int(refused.headers["retry-after"])
        assert (
            3 * 3600 - 120 <= wait <= 4 * 3600 + 120
        )  # about four hours until the oldest ages out

    def test_runs_older_than_a_day_do_not_count(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(
            make_api,
            tmp_path,
            "alice",
            max_runs_per_user_per_day=1,
            max_active_runs_per_user=0,
            max_active_runs_total=0,
        )
        post(alice)
        age_runs(api, timedelta(hours=25))
        assert post(alice).status_code == 202

    def test_every_run_counts_whatever_became_of_it(self, make_api: Any, tmp_path: Path) -> None:
        """A failed or cancelled run must not give the allowance back (that is how it is abused)."""
        api, (alice,) = build(
            make_api,
            tmp_path,
            "alice",
            max_runs_per_user_per_day=2,
            max_active_runs_per_user=0,
            max_active_runs_total=0,
        )
        post(alice)
        post(alice)
        mark_all(api, RunStatus.CANCELLED)
        assert post(alice).status_code == 429

    def test_each_user_has_their_own_day(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice, bob) = build(
            make_api,
            tmp_path,
            "alice",
            "bob",
            max_runs_per_user_per_day=1,
            max_active_runs_per_user=0,
            max_active_runs_total=0,
        )
        post(alice)
        assert post(alice).status_code == 429
        assert post(bob).status_code == 202


class TestRunsOverall:
    def test_the_server_as_a_whole_has_a_limit(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice, bob) = build(
            make_api,
            tmp_path,
            "alice",
            "bob",
            max_active_runs_total=2,
            max_active_runs_per_user=0,
        )
        post(alice)
        post(bob)
        mark_all(api, RunStatus.RUNNING)

        refused = post(alice)

        assert refused.status_code == 429
        assert "server is busy" in refused.json()["detail"]
        assert refused.headers["retry-after"] == "60"
        assert post(bob).status_code == 429  # nobody gets in while it is full

    def test_a_place_that_frees_up_goes_to_whoever_asks_next(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (alice, bob) = build(
            make_api,
            tmp_path,
            "alice",
            "bob",
            max_active_runs_total=1,
            max_active_runs_per_user=0,
        )
        post(alice)
        mark_all(api, RunStatus.RUNNING)
        assert post(bob).status_code == 429
        mark_all(api, RunStatus.COMPLETED)
        assert post(bob).status_code == 202


class TestPlacingTheLastSeat:
    def test_requests_arriving_together_cannot_both_take_the_last_place(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (alice,) = build(
            make_api,
            tmp_path,
            "alice",
            max_active_runs_per_user=0,
            max_active_runs_total=1,
            rate_limit_writes_per_minute=0,
        )
        outcomes: list[int] = []
        gate = threading.Barrier(8)

        def attempt() -> None:
            browser = web_client(alice)
            browser.cookies.update(alice.cookies)
            gate.wait()
            outcomes.append(post(browser).status_code)

        threads = [threading.Thread(target=attempt) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert outcomes.count(202) == 1
        assert outcomes.count(429) == 7
        assert api.run_count() == 1


class TestLocalModeIsNotLimited:
    def test_a_single_operator_is_never_refused_for_quota(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        """Limits set far below what is used here would refuse a signed-in user at once."""
        api = make_api(
            settings=make_settings(
                tmp_path,
                max_active_runs_per_user=1,
                max_active_runs_total=1,
                max_runs_per_user_per_day=1,
                rate_limit_writes_per_minute=1,
                rate_limit_reads_per_minute=1,
            )
        )
        for _ in range(8):
            assert api.client.post("/api/v1/runs", json=BODY).status_code == 202
            mark_all(api, RunStatus.RUNNING)
        assert {api.client.get("/api/v1/runs").status_code for _ in range(8)} == {200}

    def test_the_sign_in_routes_are_not_limited_either(self, make_api: Any, tmp_path: Path) -> None:
        """There is no sign-in in local mode: /auth/login answers 404 every time, never 429."""
        api = make_api(settings=make_settings(tmp_path, rate_limit_auth_per_minute=1))
        statuses = [
            api.client.get("/auth/login", follow_redirects=False).status_code for _ in range(6)
        ]
        assert statuses == [404] * 6
        callbacks = [api.client.get("/auth/callback").status_code for _ in range(6)]
        assert callbacks == [404] * 6


class TestRateLimits:
    def test_writes_are_limited_per_user_and_say_when_to_retry(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (alice, bob) = build(
            make_api,
            tmp_path,
            "alice",
            "bob",
            rate_limit_writes_per_minute=3,
            max_active_runs_per_user=0,
            max_active_runs_total=0,
            max_runs_per_user_per_day=0,
        )
        assert [post(alice).status_code for _ in range(3)] == [202, 202, 202]

        refused = post(alice)

        assert refused.status_code == 429
        assert "Too many requests" in refused.json()["detail"]
        assert 1 <= int(refused.headers["retry-after"]) <= 60
        assert post(bob).status_code == 202  # Bob is not affected by Alice

    def test_reads_have_their_own_allowance(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(
            make_api,
            tmp_path,
            "alice",
            rate_limit_reads_per_minute=3,
            rate_limit_writes_per_minute=2,
            max_active_runs_per_user=0,
            max_active_runs_total=0,
            max_runs_per_user_per_day=0,
        )
        assert [alice.get("/api/v1/runs").status_code for _ in range(3)] == [200, 200, 200]
        assert alice.get("/api/v1/runs").status_code == 429
        assert post(alice).status_code == 202  # reading a lot did not use up the writes

    def test_writes_do_not_use_up_the_reads(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(
            make_api,
            tmp_path,
            "alice",
            rate_limit_writes_per_minute=1,
            rate_limit_reads_per_minute=5,
            max_active_runs_per_user=0,
            max_active_runs_total=0,
            max_runs_per_user_per_day=0,
        )
        post(alice)
        assert post(alice).status_code == 429
        assert alice.get("/api/v1/runs").status_code == 200

    def test_every_run_endpoint_is_covered(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice", rate_limit_reads_per_minute=1)
        run_id = post(alice).json()["run_id"]
        assert alice.get(f"/api/v1/runs/{run_id}").status_code == 200
        for path in (f"/api/v1/runs/{run_id}", f"/api/v1/runs/{run_id}/events", "/api/v1/runs"):
            assert alice.get(path).status_code == 429

    def test_a_request_from_nobody_is_refused_as_unauthorized_not_limited(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api = make_api(settings=github_settings(tmp_path, rate_limit_reads_per_minute=1))
        stranger = web_client(api.client)
        statuses = {stranger.get("/api/v1/runs").status_code for _ in range(5)}
        assert statuses == {401}

    def test_the_limit_is_off_for_a_local_operator(self, make_api: Any) -> None:
        api = make_api()
        assert {api.client.get("/api/v1/runs").status_code for _ in range(400)} == {200}

    def test_zero_switches_it_off(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice", rate_limit_reads_per_minute=0)
        assert {alice.get("/api/v1/runs").status_code for _ in range(50)} == {200}

    def test_a_refusal_has_the_headers_a_browser_needs_to_read_it(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice", rate_limit_reads_per_minute=1)
        alice.get("/api/v1/runs")
        refused = alice.get("/api/v1/runs")
        assert refused.status_code == 429
        assert refused.headers["access-control-allow-origin"] == WEB_ORIGIN
        assert refused.headers["cache-control"] == "no-store"


class TestSignInRateLimit:
    def test_sign_in_attempts_are_limited_per_address(self, make_api: Any, tmp_path: Path) -> None:
        api = make_api(settings=github_settings(tmp_path, rate_limit_auth_per_minute=3))
        install_fake_github(api.client, "alice")
        statuses = [start_login(api.client)[0].status_code for _ in range(5)]
        assert statuses == [302, 302, 302, 429, 429]

    def test_the_callback_is_limited_too(self, make_api: Any, tmp_path: Path) -> None:
        api = make_api(settings=github_settings(tmp_path, rate_limit_auth_per_minute=2))
        install_fake_github(api.client, "alice")
        codes = [
            api.client.get("/auth/callback", params={"code": "x", "state": "y"}).status_code
            for _ in range(4)
        ]
        assert codes[2:] == [429, 429]

    def test_asking_who_is_signed_in_is_not_counted(self, make_api: Any, tmp_path: Path) -> None:
        api = make_api(settings=github_settings(tmp_path, rate_limit_auth_per_minute=1))
        assert {api.client.get("/auth/me").status_code for _ in range(10)} == {200}


class TestAllowlist:
    def test_a_listed_account_signs_in(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice", allowed_github_users="alice")
        assert alice.get("/auth/me").json()["authenticated"] is True

    def test_an_unlisted_account_is_turned_away_with_a_reason(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api = make_api(settings=github_settings(tmp_path, allowed_github_users="alice"))
        install_fake_github(api.client, "alice", "mallory")
        mallory = web_client(api.client)

        response = sign_in(mallory, "mallory")

        assert response.status_code == 302
        assert response.headers["location"].endswith("?login_error=not_allowed")
        assert "issue_solver_session" not in response.headers.get("set-cookie", "")
        assert mallory.get("/auth/me").json()["authenticated"] is False

    def test_a_refused_account_leaves_nothing_behind(self, make_api: Any, tmp_path: Path) -> None:
        api = make_api(settings=github_settings(tmp_path, allowed_github_users="alice"))
        install_fake_github(api.client, "alice", "mallory")
        sign_in(web_client(api.client), "mallory")
        with SessionLocal(bind=api.engine) as session:
            assert session.scalar(select(User).where(User.login == "mallory")) is None

    def test_a_refused_account_cannot_use_the_api(self, make_api: Any, tmp_path: Path) -> None:
        api = make_api(settings=github_settings(tmp_path, allowed_github_users="alice"))
        install_fake_github(api.client, "alice", "mallory")
        mallory = web_client(api.client)
        sign_in(mallory, "mallory")
        assert mallory.get("/api/v1/runs").status_code == 401

    def test_an_id_entry_lets_the_account_in_whatever_its_login(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api = make_api(settings=github_settings(tmp_path, allowed_github_users="id:2"))
        install_fake_github(api.client, "alice", "bob")  # ids 1 and 2
        alice, bob = web_client(api.client), web_client(api.client)
        sign_in(alice, "alice")
        sign_in(bob, "bob")
        assert alice.get("/auth/me").json()["authenticated"] is False
        assert bob.get("/auth/me").json()["authenticated"] is True

    def test_logins_match_without_regard_to_case(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice", allowed_github_users="ALICE")
        assert alice.get("/auth/me").json()["authenticated"] is True

    def test_an_empty_list_lets_everyone_in(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice, bob) = build(make_api, tmp_path, "alice", "bob", allowed_github_users="")
        assert alice.get("/auth/me").json()["authenticated"] is True
        assert bob.get("/auth/me").json()["authenticated"] is True

    def test_taking_a_name_off_the_list_ends_an_open_session_at_once(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (alice, bob) = build(
            make_api, tmp_path, "alice", "bob", allowed_github_users="alice,bob"
        )
        assert bob.get("/api/v1/runs").status_code == 200

        # The operator edits ALLOWED_GITHUB_USERS and restarts: the same app now has a shorter list.
        api.client.app.state.settings = github_settings(tmp_path, allowed_github_users="alice")

        assert bob.get("/api/v1/runs").status_code == 401
        assert bob.get("/auth/me").json()["authenticated"] is False
        assert alice.get("/api/v1/runs").status_code == 200

    def test_the_allowlist_does_not_apply_without_sign_in(self, make_api: Any) -> None:
        api = make_api()  # local mode
        assert api.client.get("/api/v1/runs").status_code == 200
