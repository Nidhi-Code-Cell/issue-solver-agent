"""Sign-in routes: login, callback, me and logout, and the ways each can be abused."""

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from auth_support import (
    API_ORIGIN,
    ENCRYPTION_KEY,
    WEB_ORIGIN,
    WEB_URL,
    cookie_named,
    cookie_value,
    github_settings,
    install_fake_github,
    set_cookies,
    sign_in,
    start_login,
    web_client,
)
from issue_solver.core.crypto import TokenCipher, hash_secret
from issue_solver.db.models import AuthSession, User
from issue_solver.db.session import SessionLocal

SESSION = "issue_solver_session"
STATE = "issue_solver_oauth_state"


@pytest.fixture
def secured(make_api: Any, tmp_path: Path) -> Any:
    """A running app in sign-in mode, a fake GitHub that knows alice and bob, and a browser."""
    api = make_api(settings=github_settings(tmp_path))
    fake = install_fake_github(api.client, "alice", "bob")
    api.client.headers["Origin"] = WEB_ORIGIN
    return api, fake


def rows(api: Any, model: Any) -> list[Any]:
    with SessionLocal(bind=api.engine) as session:
        return list(session.scalars(select(model)))


def login_error(response: Any) -> str | None:
    values = parse_qs(urlsplit(response.headers["location"]).query).get("login_error")
    return values[0] if values else None


class TestLogin:
    def test_it_sends_the_browser_to_github_with_a_fresh_state(self, secured: Any) -> None:
        api, _ = secured
        response, state = start_login(api.client)

        assert response.status_code == 302
        assert response.headers["location"].startswith("https://github.test/login/oauth/authorize?")
        assert len(state) >= 43  # 256 bits
        assert cookie_value(response, STATE) == state

    def test_the_state_cookie_is_short_lived_private_and_only_for_the_auth_pages(
        self, secured: Any
    ) -> None:
        api, _ = secured
        line = cookie_named(start_login(api.client)[0], STATE) or ""
        lowered = line.lower()
        assert "httponly" in lowered
        assert "samesite=lax" in lowered
        assert "path=/auth" in lowered
        assert "max-age=600" in lowered
        assert "secure" not in lowered  # this test app is served over plain http

    def test_every_login_gets_a_different_state(self, secured: Any) -> None:
        api, _ = secured
        states = {start_login(api.client)[1] for _ in range(5)}
        assert len(states) == 5

    def test_login_never_creates_a_session(self, secured: Any) -> None:
        api, _ = secured
        response, _ = start_login(api.client)
        assert cookie_named(response, SESSION) is None
        assert rows(api, AuthSession) == []

    def test_the_browser_can_only_be_sent_to_github(self, secured: Any) -> None:
        api, _ = secured
        response = api.client.get(
            "/auth/login",
            params={
                "next": "https://evil.example",
                "redirect_uri": "https://evil.example/x",
                "state": "mine",
            },
            follow_redirects=False,
        )
        location = response.headers["location"]
        assert urlsplit(location).netloc == "github.test"
        assert "evil.example" not in location
        assert parse_qs(urlsplit(location).query)["state"][0] != "mine"

    def test_it_does_not_exist_in_local_mode(self, make_api: Any) -> None:
        api = make_api()
        assert api.client.get("/auth/login", follow_redirects=False).status_code == 404

    def test_over_https_the_state_cookie_is_marked_secure(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        settings = github_settings(
            tmp_path,
            oauth_redirect_url="https://agent.example.com/auth/callback",
            web_app_url="https://app.example.com",
            cors_allowed_origins="https://app.example.com",
        )
        api = make_api(settings=settings)
        install_fake_github(api.client, "alice")
        line = cookie_named(start_login(api.client)[0], STATE) or ""
        assert "secure" in line.lower()


class TestCallbackSuccess:
    def test_it_signs_the_user_in_and_goes_back_to_the_web_app(self, secured: Any) -> None:
        api, _ = secured
        response = sign_in(api.client, "alice")

        assert response.status_code == 302
        assert response.headers["location"] == WEB_URL
        assert cookie_value(response, SESSION)

        me = api.client.get("/auth/me").json()
        assert me["authenticated"] is True
        assert me["user"]["login"] == "alice"

    def test_the_session_cookie_is_private_lax_site_wide_and_expires(self, secured: Any) -> None:
        api, _ = secured
        line = (cookie_named(sign_in(api.client, "alice"), SESSION) or "").lower()
        assert "httponly" in line
        assert "samesite=lax" in line
        assert re.search(r"path=/(;|$)", line)
        assert "max-age=86400" in line
        assert "secure" not in line  # plain http in this test

    def test_the_lifetime_follows_the_setting(self, make_api: Any, tmp_path: Path) -> None:
        api = make_api(settings=github_settings(tmp_path, session_ttl_hours=2))
        install_fake_github(api.client, "alice")
        line = (cookie_named(sign_in(api.client, "alice"), SESSION) or "").lower()
        assert "max-age=7200" in line

    def test_over_https_the_cookie_is_host_prefixed_and_secure(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        settings = github_settings(
            tmp_path,
            oauth_redirect_url="https://agent.example.com/auth/callback",
            web_app_url="https://app.example.com",
            cors_allowed_origins="https://app.example.com",
        )
        api = make_api(settings=settings)
        install_fake_github(api.client, "alice")
        browser = web_client(
            api.client, base_url="https://agent.example.com"
        )  # sends Secure cookies back
        line = cookie_named(sign_in(browser, "alice"), "__Host-" + SESSION) or ""
        lowered = line.lower()
        assert line, "the session cookie should carry the __Host- prefix over https"
        assert "secure" in lowered and "httponly" in lowered
        assert "path=/" in lowered
        assert "domain" not in lowered  # a __Host- cookie must not name a domain
        assert browser.get("/auth/me").json()["authenticated"] is True  # and it works

    def test_the_state_cookie_is_used_up(self, secured: Any) -> None:
        api, _ = secured
        line = (cookie_named(sign_in(api.client, "alice"), STATE) or "").lower()
        assert "max-age=0" in line or "expires=thu, 01 jan 1970" in line

    def test_the_database_holds_only_the_hash_of_the_session(self, secured: Any) -> None:
        api, _ = secured
        raw = cookie_value(sign_in(api.client, "alice"), SESSION) or ""
        stored = rows(api, AuthSession)
        assert len(stored) == 1
        assert stored[0].id == hash_secret(raw)
        assert stored[0].id != raw

    def test_the_users_token_is_stored_encrypted(self, secured: Any) -> None:
        api, fake = secured
        sign_in(api.client, "alice")
        (user,) = rows(api, User)

        assert (user.github_id, user.login) == (1, "alice")
        assert "gho_" not in user.github_token_encrypted
        assert fake.token_for("alice") not in user.github_token_encrypted
        assert TokenCipher(ENCRYPTION_KEY).decrypt(user.github_token_encrypted) == fake.token_for(
            "alice"
        )

    def test_a_token_never_appears_in_anything_the_browser_receives(self, secured: Any) -> None:
        api, fake = secured
        response = sign_in(api.client, "alice")
        token = fake.token_for("alice")
        everything = response.text + str(dict(response.headers)) + api.client.get("/auth/me").text
        assert token not in everything
        assert "gho_" not in everything

    def test_signing_in_again_updates_the_same_user_instead_of_adding_one(
        self, secured: Any
    ) -> None:
        api, fake = secured
        sign_in(api.client, "alice")
        fake.accounts["alice"] = type(fake.accounts["alice"])(
            github_id=1, login="alice-renamed", name="Alice A.", avatar_url=None
        )
        sign_in(api.client, "alice")

        (user,) = rows(api, User)
        assert (user.login, user.name) == ("alice-renamed", "Alice A.")

    def test_two_people_get_two_users(self, secured: Any) -> None:
        api, _ = secured
        sign_in(api.client, "alice")
        sign_in(web_client(api.client), "bob")
        assert sorted(u.login for u in rows(api, User)) == ["alice", "bob"]

    def test_a_session_planted_before_sign_in_is_not_the_one_that_ends_up_signed_in(
        self, secured: Any
    ) -> None:
        api, _ = secured
        # An attacker who can set a cookie for this site (for example from a sibling sub-domain)
        # plants a value they know, hoping the victim's sign-in will attach itself to it.
        api.client.cookies.set(SESSION, "attacker-chosen-value", domain="testserver.local")
        response = sign_in(api.client, "alice")

        issued = cookie_value(response, SESSION)
        assert (
            issued and issued != "attacker-chosen-value"
        )  # a brand new value, not the planted one
        attacker = web_client(api.client)
        attacker.cookies.set(SESSION, "attacker-chosen-value")
        assert attacker.get("/api/v1/runs").status_code == 401
        assert attacker.get("/auth/me").json()["authenticated"] is False

    def test_expired_sessions_are_cleaned_up_at_sign_in(self, secured: Any) -> None:
        api, _ = secured
        sign_in(api.client, "alice")
        with SessionLocal(bind=api.engine) as session:
            for row in session.scalars(select(AuthSession)):
                row.expires_at = datetime.now(UTC) - timedelta(hours=1)
            session.commit()
        sign_in(web_client(api.client), "bob")
        assert len(rows(api, AuthSession)) == 1


class TestCallbackRefusals:
    def refused(self, response: Any, why: str, api: Any, fake: Any) -> None:
        assert response.status_code == 302
        assert login_error(response) == why
        assert cookie_named(response, SESSION) is None
        assert rows(api, AuthSession) == []
        assert rows(api, User) == []
        assert fake.exchanged == []  # GitHub was never asked to trade the code

    def test_a_wrong_state_ends_the_attempt_before_anything_else(self, secured: Any) -> None:
        api, fake = secured
        start_login(api.client)
        response = api.client.get(
            "/auth/callback", params={"code": "alice", "state": "forged"}, follow_redirects=False
        )
        self.refused(response, "invalid_state", api, fake)

    def test_a_missing_state_cookie_is_refused(self, secured: Any) -> None:
        api, fake = secured
        stranger = web_client(api.client)  # never visited /auth/login
        response = stranger.get(
            "/auth/callback", params={"code": "alice", "state": "x" * 43}, follow_redirects=False
        )
        self.refused(response, "invalid_state", api, fake)

    def test_a_missing_state_value_is_refused(self, secured: Any) -> None:
        api, fake = secured
        start_login(api.client)
        response = api.client.get(
            "/auth/callback", params={"code": "alice"}, follow_redirects=False
        )
        self.refused(response, "invalid_state", api, fake)

    def test_a_state_from_another_browser_is_refused(self, secured: Any) -> None:
        # The attacker starts a sign-in, then tricks the victim's browser into finishing it.
        api, fake = secured
        _, attackers_state = start_login(web_client(api.client))
        victim = web_client(api.client)
        start_login(victim)
        response = victim.get(
            "/auth/callback",
            params={"code": "alice", "state": attackers_state},
            follow_redirects=False,
        )
        self.refused(response, "invalid_state", api, fake)

    def test_a_used_state_cannot_be_replayed(self, secured: Any) -> None:
        api, fake = secured
        _, state = start_login(api.client)
        first = api.client.get(
            "/auth/callback", params={"code": "alice", "state": state}, follow_redirects=False
        )
        assert login_error(first) is None

        second = api.client.get(
            "/auth/callback", params={"code": "bob", "state": state}, follow_redirects=False
        )
        assert login_error(second) == "invalid_state"
        assert fake.exchanged == ["alice"]

    def test_a_refusal_also_uses_up_the_state(self, secured: Any) -> None:
        api, _ = secured
        _, state = start_login(api.client)
        api.client.get(
            "/auth/callback", params={"code": "alice", "state": "forged"}, follow_redirects=False
        )
        retry = api.client.get(
            "/auth/callback", params={"code": "alice", "state": state}, follow_redirects=False
        )
        assert login_error(retry) == "invalid_state"

    def test_the_user_saying_no_is_reported_and_nothing_is_exchanged(self, secured: Any) -> None:
        api, fake = secured
        _, state = start_login(api.client)
        response = api.client.get(
            "/auth/callback",
            params={"error": "access_denied", "state": state},
            follow_redirects=False,
        )
        self.refused(response, "access_denied", api, fake)

    def test_any_other_github_error_gets_a_generic_code_not_githubs_words(
        self, secured: Any
    ) -> None:
        api, fake = secured
        _, state = start_login(api.client)
        response = api.client.get(
            "/auth/callback",
            params={"error": "<script>alert(1)</script>", "state": state},
            follow_redirects=False,
        )
        self.refused(response, "github_error", api, fake)
        assert "script" not in response.headers["location"]

    @pytest.mark.parametrize("code", ["a b", "<script>", "x;y", "../x", "a\nb", "é"])
    def test_a_code_with_odd_characters_is_never_passed_on(self, secured: Any, code: str) -> None:
        api, fake = secured
        _, state = start_login(api.client)
        response = api.client.get(
            "/auth/callback", params={"code": code, "state": state}, follow_redirects=False
        )
        self.refused(response, "github_error", api, fake)

    def test_a_missing_code_is_refused(self, secured: Any) -> None:
        api, fake = secured
        _, state = start_login(api.client)
        response = api.client.get("/auth/callback", params={"state": state}, follow_redirects=False)
        self.refused(response, "github_error", api, fake)

    def test_an_enormous_code_is_rejected_outright(self, secured: Any) -> None:
        api, fake = secured
        _, state = start_login(api.client)
        response = api.client.get(
            "/auth/callback", params={"code": "a" * 5000, "state": state}, follow_redirects=False
        )
        assert response.status_code == 422
        assert rows(api, AuthSession) == [] and fake.exchanged == []

    def test_a_failed_code_exchange_signs_nobody_in(self, secured: Any) -> None:
        api, fake = secured
        fake.fail_exchange_for.add("alice")
        response = sign_in(api.client, "alice")
        assert login_error(response) == "github_error"
        assert cookie_named(response, SESSION) is None
        assert rows(api, AuthSession) == [] and rows(api, User) == []

    def test_a_failed_identity_lookup_signs_nobody_in_and_stores_nothing(
        self, secured: Any
    ) -> None:
        api, fake = secured
        fake.fail_identity_for.add("alice")
        response = sign_in(api.client, "alice")
        assert login_error(response) == "github_error"
        assert rows(api, AuthSession) == [] and rows(api, User) == []

    def test_a_failure_never_puts_githubs_message_in_the_address(self, secured: Any) -> None:
        api, fake = secured
        fake.fail_exchange_for.add("alice")
        location = sign_in(api.client, "alice").headers["location"]
        assert urlsplit(location).query == "login_error=github_error"
        assert "refused" not in location

    def test_it_does_not_exist_in_local_mode(self, make_api: Any) -> None:
        api = make_api()
        response = api.client.get(
            "/auth/callback", params={"code": "x", "state": "y"}, follow_redirects=False
        )
        assert response.status_code == 404


class TestMe:
    def test_nobody_is_signed_in_at_first(self, secured: Any) -> None:
        api, _ = secured
        response = api.client.get("/auth/me")
        assert response.status_code == 200
        assert response.json() == {"mode": "github", "authenticated": False, "user": None}
        assert response.headers["cache-control"] == "no-store"

    def test_it_says_who_signed_in_and_nothing_secret(self, secured: Any) -> None:
        api, _ = secured
        sign_in(api.client, "alice")
        body = api.client.get("/auth/me").json()
        assert body["user"].keys() == {"login", "name", "avatar_url"}
        assert body["mode"] == "github"

    @pytest.mark.parametrize(
        "value", ["", "garbage", "a" * 20_000, "x" * 43, "'; DROP TABLE users;--", "%C3%A9%00"]
    )
    def test_a_cookie_that_is_not_a_session_means_not_signed_in(
        self, secured: Any, value: str
    ) -> None:
        api, _ = secured
        stranger = web_client(api.client)
        stranger.headers["Cookie"] = f"{SESSION}={value}"
        assert stranger.get("/auth/me").json()["authenticated"] is False

    def test_a_changed_cookie_is_not_a_session(self, secured: Any) -> None:
        api, _ = secured
        raw = cookie_value(sign_in(api.client, "alice"), SESSION) or ""
        stranger = web_client(api.client)
        stranger.cookies.set(SESSION, raw[:-1] + ("A" if raw[-1] != "A" else "B"))
        assert stranger.get("/auth/me").json()["authenticated"] is False

    def test_an_expired_session_no_longer_works_and_is_removed(self, secured: Any) -> None:
        api, _ = secured
        sign_in(api.client, "alice")
        with SessionLocal(bind=api.engine) as session:
            for row in session.scalars(select(AuthSession)):
                row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            session.commit()

        assert api.client.get("/auth/me").json()["authenticated"] is False
        assert api.client.get("/api/v1/runs").status_code == 401
        assert rows(api, AuthSession) == []

    def test_local_mode_has_no_sign_in_but_works(self, make_api: Any) -> None:
        api = make_api()
        assert api.client.get("/auth/me").json() == {
            "mode": "local",
            "authenticated": True,
            "user": None,
        }


class TestLogout:
    def test_it_ends_the_session_on_the_server_and_clears_the_cookie(self, secured: Any) -> None:
        api, _ = secured
        raw = cookie_value(sign_in(api.client, "alice"), SESSION) or ""

        response = api.client.post("/auth/logout")

        assert response.status_code == 200 and response.json() == {"signed_out": True}
        assert rows(api, AuthSession) == []
        assert "max-age=0" in (cookie_named(response, SESSION) or "").lower()
        assert api.client.get("/auth/me").json()["authenticated"] is False

        stolen = web_client(api.client)
        stolen.cookies.set(SESSION, raw)  # someone who copied the cookie earlier
        assert stolen.get("/api/v1/runs").status_code == 401

    def test_it_is_refused_when_it_does_not_come_from_the_web_app(self, secured: Any) -> None:
        api, _ = secured
        sign_in(api.client, "alice")
        for origin in (None, "https://evil.example"):
            other = web_client(api.client, origin=origin)
            other.cookies.set(SESSION, api.client.cookies.get(SESSION) or "")
            assert other.post("/auth/logout").status_code == 403
        assert len(rows(api, AuthSession)) == 1

    def test_signing_out_when_not_signed_in_is_fine(self, secured: Any) -> None:
        api, _ = secured
        assert api.client.post("/auth/logout").status_code == 200

    def test_it_only_ends_the_callers_own_session(self, secured: Any) -> None:
        api, _ = secured
        sign_in(api.client, "alice")
        bob = web_client(api.client)
        sign_in(bob, "bob")

        api.client.post("/auth/logout")

        assert bob.get("/auth/me").json()["user"]["login"] == "bob"
        assert len(rows(api, AuthSession)) == 1

    def test_it_does_not_exist_in_local_mode(self, make_api: Any) -> None:
        api = make_api()
        assert api.client.post("/auth/logout").status_code == 404

    def test_the_cookie_name_matches_the_mode_when_clearing_over_https(
        self, make_api: Any, tmp_path: Path
    ) -> None:
        settings = github_settings(
            tmp_path,
            oauth_redirect_url="https://agent.example.com/auth/callback",
            web_app_url="https://app.example.com",
            cors_allowed_origins="https://app.example.com",
        )
        api = make_api(settings=settings)
        install_fake_github(api.client, "alice")
        api.client.headers["Origin"] = "https://app.example.com"
        response = api.client.post("/auth/logout")
        assert any(line.startswith("__Host-" + SESSION + "=") for line in set_cookies(response))


class TestSignInPagesAreNotCached:
    def test_every_auth_response_says_not_to_store_it(self, secured: Any) -> None:
        api, _ = secured
        responses = [
            api.client.get("/auth/login", follow_redirects=False),
            api.client.get("/auth/me"),
            api.client.post("/auth/logout"),
            api.client.get(
                "/auth/callback", params={"code": "x", "state": "y"}, follow_redirects=False
            ),
        ]
        assert all(r.headers.get("cache-control") == "no-store" for r in responses)


def test_the_api_origin_is_accepted_for_its_own_pages(secured: Any) -> None:
    """The API's own /docs page (same origin as the callback) may log out."""
    api, _ = secured
    api.client.headers["Origin"] = API_ORIGIN
    assert api.client.post("/auth/logout").status_code == 200
