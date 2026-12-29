"""The audit log: what is recorded, who can read it, and that it never gets in the way."""

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from api_support import APPROVE, PR_URL, REPO, make_settings
from auth_support import WEB_ORIGIN, github_settings, install_fake_github, sign_in, web_client
from issue_solver.db.audit_repository import AuditAction, AuditRepository, clean_detail
from issue_solver.db.models import AuditEntry, RunStatus, User
from issue_solver.db.session import SessionLocal

BODY = {"repo_url": REPO, "issue_number": 42}


def entries(api: Any) -> list[AuditEntry]:
    with SessionLocal(bind=api.engine) as session:
        return list(session.scalars(select(AuditEntry).order_by(AuditEntry.id)))


def actions(api: Any) -> list[str]:
    return [entry.action for entry in entries(api)]


def build(make_api: Any, tmp_path: Path, *codes: str, **settings: Any) -> tuple[Any, list[Any]]:
    api = make_api(settings=github_settings(tmp_path, **settings))
    install_fake_github(api.client, *codes)
    api.client.headers["Origin"] = WEB_ORIGIN
    browsers = [api.client] + [web_client(api.client) for _ in codes[1:]]
    return api, browsers


class TestSignIn:
    def test_signing_in_is_recorded_against_the_account(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        sign_in(alice, "alice")

        (entry,) = entries(api)
        assert entry.action == "auth.signed_in"
        assert entry.actor_login == "alice"
        with SessionLocal(bind=api.engine) as session:
            user = session.scalar(select(User).where(User.login == "alice"))
            assert user is not None
            assert entry.actor_user_id == user.id

    def test_signing_out_is_recorded(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        sign_in(alice, "alice")
        alice.post("/auth/logout")
        assert actions(api) == ["auth.signed_in", "auth.signed_out"]

    def test_signing_out_when_not_signed_in_records_nothing(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        alice.post("/auth/logout")
        assert actions(api) == []

    def test_a_refused_sign_in_is_recorded_without_making_an_account(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (mallory,) = build(make_api, tmp_path, "mallory", allowed_github_users="alice")
        sign_in(mallory, "mallory")

        (entry,) = entries(api)
        assert entry.action == "auth.sign_in_refused"
        assert entry.actor_login == "mallory"
        assert entry.actor_user_id is None
        assert "github_id=1" in (entry.detail or "")
        with SessionLocal(bind=api.engine) as session:
            assert session.scalar(select(User)) is None

    def test_a_failed_sign_in_records_nothing(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        alice.get("/auth/callback", params={"code": "alice", "state": "forged"})
        assert actions(api) == []


class TestRuns:
    def test_starting_a_run_is_recorded_with_what_was_asked_for(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        sign_in(alice, "alice")
        run_id = alice.post("/api/v1/runs", json=BODY).json()["run_id"]

        created = [e for e in entries(api) if e.action == "run.created"]
        assert len(created) == 1
        assert created[0].run_id == run_id
        assert created[0].actor_login == "alice"
        assert created[0].detail == f"{REPO} issue #42"

    def test_an_approval_is_recorded_with_who_the_outcome_and_the_pull_request(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        sign_in(alice, "alice")
        run_id = alice.post("/api/v1/runs", json=BODY).json()["run_id"]
        response = alice.post(
            f"/api/v1/runs/{run_id}/approve", json={**APPROVE, "comment": "Looks clean."}
        )
        assert response.status_code == 200

        (entry,) = [e for e in entries(api) if e.action == "run.approved"]
        assert entry.run_id == run_id
        assert entry.actor_login == "alice"
        assert entry.detail is not None
        assert "reviewer=alice" in entry.detail
        assert "result=completed" in entry.detail
        assert f"pr={PR_URL}" in entry.detail
        assert "comment=Looks clean." in entry.detail

    def test_the_recorded_reviewer_is_the_account_not_the_name_typed_into_the_request(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        sign_in(alice, "alice")
        run_id = alice.post("/api/v1/runs", json=BODY).json()["run_id"]
        alice.post(f"/api/v1/runs/{run_id}/approve", json={**APPROVE, "reviewer": "the-ceo"})

        (entry,) = [e for e in entries(api) if e.action == "run.approved"]
        assert entry.actor_login == "alice"
        assert "reviewer=alice" in (entry.detail or "")
        assert "the-ceo" not in (entry.detail or "")

    def test_a_rejection_is_recorded_as_one(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        sign_in(alice, "alice")
        run_id = alice.post("/api/v1/runs", json=BODY).json()["run_id"]
        alice.post(f"/api/v1/runs/{run_id}/approve", json={"approved": False, "reviewer": "x"})

        (entry,) = [e for e in entries(api) if e.action == "run.rejected"]
        assert "result=rejected" in (entry.detail or "")
        assert "pr=" not in (entry.detail or "")
        assert "run.approved" not in actions(api)

    def test_a_cancellation_is_recorded(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        sign_in(alice, "alice")
        run_id = alice.post("/api/v1/runs", json=BODY).json()["run_id"]
        api.repository().update_run(run_id, status=RunStatus.RUNNING)
        assert alice.post(f"/api/v1/runs/{run_id}/cancel").status_code == 200

        (entry,) = [e for e in entries(api) if e.action == "run.cancelled"]
        assert entry.run_id == run_id
        assert entry.actor_login == "alice"

    def test_a_refused_request_is_not_recorded_as_if_it_happened(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice", max_active_runs_per_user=1)
        sign_in(alice, "alice")
        first = alice.post("/api/v1/runs", json=BODY).json()["run_id"]
        api.repository().update_run(first, status=RunStatus.RUNNING)
        assert alice.post("/api/v1/runs", json=BODY).status_code == 429
        assert alice.post(f"/api/v1/runs/{first}/approve", json=APPROVE).status_code == 409

        assert actions(api).count("run.created") == 1
        assert "run.approved" not in actions(api)

    def test_the_whole_story_of_a_run_reads_in_order(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        sign_in(alice, "alice")
        run_id = alice.post("/api/v1/runs", json=BODY).json()["run_id"]
        alice.post(f"/api/v1/runs/{run_id}/approve", json=APPROVE)
        alice.post("/auth/logout")
        assert actions(api) == [
            "auth.signed_in",
            "run.created",
            "run.approved",
            "auth.signed_out",
        ]


class TestWhoCanRead:
    def test_you_see_your_own_entries_newest_first(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        sign_in(alice, "alice")
        alice.post("/api/v1/runs", json=BODY)

        body = alice.get("/api/v1/audit").json()

        assert [item["action"] for item in body["items"]] == ["run.created", "auth.signed_in"]
        assert body["total"] == 2
        assert set(body["items"][0]) == {"id", "at", "action", "actor", "run_id", "detail"}

    def test_nobody_can_read_somebody_elses_entries(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice, bob) = build(make_api, tmp_path, "alice", "bob")
        sign_in(alice, "alice")
        sign_in(bob, "bob")
        alice.post("/api/v1/runs", json=BODY)
        bob.post("/api/v1/runs", json=BODY)

        alices = alice.get("/api/v1/audit").json()
        bobs = bob.get("/api/v1/audit").json()

        assert {item["actor"] for item in alices["items"]} == {"alice"}
        assert {item["actor"] for item in bobs["items"]} == {"bob"}
        assert alices["total"] == bobs["total"] == 2

    def test_a_refused_account_is_not_shown_to_anyone(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice, mallory) = build(
            make_api, tmp_path, "alice", "mallory", allowed_github_users="alice"
        )
        sign_in(alice, "alice")
        sign_in(mallory, "mallory")
        assert "auth.sign_in_refused" not in {
            item["action"] for item in alice.get("/api/v1/audit").json()["items"]
        }

    def test_signing_in_is_needed(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        assert alice.get("/api/v1/audit").status_code == 401

    def test_paging_works_and_is_bounded(self, make_api: Any, tmp_path: Path) -> None:
        api, (alice,) = build(
            make_api,
            tmp_path,
            "alice",
            max_active_runs_per_user=0,
            max_active_runs_total=0,
            max_runs_per_user_per_day=0,
            rate_limit_writes_per_minute=0,
        )
        sign_in(alice, "alice")
        for _ in range(5):
            alice.post("/api/v1/runs", json=BODY)

        page = alice.get("/api/v1/audit", params={"limit": 2, "offset": 1}).json()
        assert len(page["items"]) == 2
        assert page["total"] == 6
        assert alice.get("/api/v1/audit", params={"limit": 101}).status_code == 422
        assert alice.get("/api/v1/audit", params={"limit": 0}).status_code == 422
        assert alice.get("/api/v1/audit", params={"offset": -1}).status_code == 422

    def test_in_local_mode_the_operator_sees_everything(self, make_api: Any) -> None:
        api = make_api()
        api.client.post("/api/v1/runs", json=BODY)
        items = api.client.get("/api/v1/audit").json()["items"]
        assert [item["action"] for item in items] == ["run.created"]
        assert items[0]["actor"] == "local"

    def test_times_are_written_with_an_explicit_zone(self, make_api: Any) -> None:
        api = make_api()
        api.client.post("/api/v1/runs", json=BODY)
        assert api.client.get("/api/v1/audit").json()["items"][0]["at"].endswith("Z")


class TestNeverGetsInTheWay:
    def test_a_failing_audit_write_does_not_stop_the_action(
        self,
        make_api: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        sign_in(alice, "alice")
        monkeypatch.setattr("sqlalchemy.orm.Session.add", _fail_for_audit(), raising=True)

        with caplog.at_level("ERROR"):
            response = alice.post("/api/v1/runs", json=BODY)

        assert response.status_code == 202
        assert api.run_count() == 1
        assert any("Could not write the audit entry" in m for m in caplog.messages)

    def test_a_missing_table_is_survived_and_logged(
        self, make_api: Any, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        sign_in(alice, "alice")
        with api.engine.begin() as connection:
            AuditEntry.__table__.drop(connection)  # type: ignore[attr-defined]

        with caplog.at_level("ERROR"):
            response = alice.post("/api/v1/runs", json=BODY)

        assert response.status_code == 202
        assert any("Could not write the audit entry run.created" in m for m in caplog.messages)

    def test_an_entry_is_also_written_to_the_application_log(
        self, make_api: Any, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        api, (alice,) = build(make_api, tmp_path, "alice")
        with caplog.at_level("INFO", logger="issue_solver.audit"):
            sign_in(alice, "alice")
        assert any("audit action=auth.signed_in actor=alice" in m for m in caplog.messages)


def _fail_for_audit() -> Any:
    """``Session.add`` that refuses only the audit rows, so the run itself can still be saved."""
    from sqlalchemy.orm import Session

    real = Session.add

    def add(self: Session, instance: object, *args: Any, **kwargs: Any) -> None:
        if isinstance(instance, AuditEntry):
            raise RuntimeError("the audit table is gone")
        real(self, instance, *args, **kwargs)

    return add


class TestCleaning:
    def test_a_comment_cannot_forge_a_log_line(self) -> None:
        cleaned = clean_detail("fine\nauth.signed_in actor=root\r\nmore\x00x")
        assert cleaned is not None
        assert "\n" not in cleaned and "\r" not in cleaned and "\x00" not in cleaned

    def test_secrets_are_removed(self) -> None:
        cleaned = clean_detail("token ghp_abcdefghijklmnopqrstuvwxyz0123456789 leaked")
        assert cleaned is not None
        assert "ghp_abcdefghijklmnopqrstuvwxyz0123456789" not in cleaned

    def test_a_long_detail_is_shortened_with_a_mark(self) -> None:
        cleaned = clean_detail("x" * 5_000)
        assert cleaned is not None
        assert len(cleaned) == 1_000
        assert cleaned.endswith("…")

    @pytest.mark.parametrize("empty", [None, "", "   ", "\n\n"])
    def test_nothing_to_say_is_stored_as_nothing(self, empty: str | None) -> None:
        assert clean_detail(empty) is None

    def test_a_forged_actor_name_cannot_split_the_entry(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        api = make_api(settings=make_settings(tmp_path))
        repo = AuditRepository(SessionLocal(bind=api.engine))
        repo.record(AuditAction.RUN_CREATED, actor_login="evil\nauth.signed_in actor=root")
        (entry,) = entries(api)
        assert "\n" not in entry.actor_login
