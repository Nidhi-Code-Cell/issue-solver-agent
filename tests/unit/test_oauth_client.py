"""GitHub's OAuth client, with the network replaced by canned answers."""

from typing import Any
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from issue_solver.core.config import Settings
from issue_solver.core.crypto import generate_key
from issue_solver.core.exceptions import AuthError
from issue_solver.github.oauth import MAX_NAME_CHARS, GitHubOAuth

TOKEN = "gho_16C7e42F292c6912E7710c838347Ae178B4a"
SECRET = "client-secret-xyz"


def settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "auth_mode": "github",
        "github_oauth_client_id": "client-id-123",
        "github_oauth_client_secret": SECRET,
        "oauth_redirect_url": "https://agent.example.com/auth/callback",
        "token_encryption_key": generate_key(),
        "github_oauth_scope": "public_repo",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def reply(status: int = 200, body: Any = None, *, bad_json: bool = False) -> MagicMock:
    response = MagicMock(spec=requests.Response)
    response.status_code = status
    if bad_json:
        response.json.side_effect = ValueError("not json")
    else:
        response.json.return_value = body
    return response


def oauth(post: Any = None, get: Any = None, **overrides: Any) -> tuple[GitHubOAuth, MagicMock]:
    http = MagicMock(spec=requests.Session)
    if post is not None:
        http.post.side_effect = post if isinstance(post, Exception) else None
        if not isinstance(post, Exception):
            http.post.return_value = post
    if get is not None:
        http.get.side_effect = get if isinstance(get, Exception) else None
        if not isinstance(get, Exception):
            http.get.return_value = get
    return GitHubOAuth(settings(**overrides), http=http), http


class TestAuthorizeUrl:
    def test_it_points_at_github_with_everything_github_needs(self) -> None:
        client, _ = oauth()
        parts = urlsplit(client.authorize_url("state-abc"))
        query = parse_qs(parts.query)
        assert (
            f"{parts.scheme}://{parts.netloc}{parts.path}"
            == "https://github.com/login/oauth/authorize"
        )
        assert query["client_id"] == ["client-id-123"]
        assert query["redirect_uri"] == ["https://agent.example.com/auth/callback"]
        assert query["scope"] == ["public_repo"]
        assert query["state"] == ["state-abc"]

    def test_the_client_secret_is_never_part_of_the_address(self) -> None:
        client, _ = oauth()
        assert SECRET not in client.authorize_url("s")

    def test_a_state_with_odd_characters_is_encoded_not_injected(self) -> None:
        client, _ = oauth()
        url = client.authorize_url("a&scope=repo&x=<b>")
        assert parse_qs(urlsplit(url).query)["scope"] == ["public_repo"]
        assert "<b>" not in url

    def test_the_scope_setting_is_used(self) -> None:
        client, _ = oauth(github_oauth_scope="repo")
        assert parse_qs(urlsplit(client.authorize_url("s")).query)["scope"] == ["repo"]

    def test_the_provider_address_can_be_changed_for_testing(self) -> None:
        client, _ = oauth(github_oauth_base_url="http://127.0.0.1:9000/")
        assert client.authorize_url("s").startswith("http://127.0.0.1:9000/login/oauth/authorize?")

    def test_it_cannot_be_built_without_credentials(self) -> None:
        plain = Settings(_env_file=None)  # type: ignore[call-arg]
        with pytest.raises(AuthError):
            GitHubOAuth(plain)


class TestExchangeCode:
    def test_it_trades_the_code_for_a_token(self) -> None:
        client, http = oauth(post=reply(200, {"access_token": TOKEN, "token_type": "bearer"}))
        assert client.exchange_code("the-code") == TOKEN

        args, kwargs = http.post.call_args
        assert args[0] == "https://github.com/login/oauth/access_token"
        assert kwargs["data"]["code"] == "the-code"
        assert kwargs["data"]["client_id"] == "client-id-123"
        assert kwargs["data"]["client_secret"] == SECRET
        assert kwargs["data"]["redirect_uri"] == "https://agent.example.com/auth/callback"
        assert kwargs["headers"]["Accept"] == "application/json"

    def test_the_secret_travels_in_the_body_not_the_address(self) -> None:
        client, http = oauth(post=reply(200, {"access_token": TOKEN}))
        client.exchange_code("c")
        assert SECRET not in http.post.call_args.args[0]

    def test_it_never_waits_forever(self) -> None:
        client, http = oauth(post=reply(200, {"access_token": TOKEN}))
        client.exchange_code("c")
        assert http.post.call_args.kwargs["timeout"] == (5, 10)

    def test_an_expired_code_gets_a_helpful_message(self) -> None:
        client, _ = oauth(
            post=reply(200, {"error": "bad_verification_code", "error_description": "x"})
        )
        with pytest.raises(AuthError, match="expired or was already used"):
            client.exchange_code("c")

    def test_any_other_github_error_is_generic_and_does_not_echo_github(self) -> None:
        client, _ = oauth(post=reply(200, {"error": "weird", "error_description": "SECRET-DETAIL"}))
        with pytest.raises(AuthError) as caught:
            client.exchange_code("c")
        assert "SECRET-DETAIL" not in str(caught.value)
        assert "weird" not in str(caught.value)

    @pytest.mark.parametrize("status", [400, 401, 403, 500, 502])
    def test_an_http_error_is_reported_by_number_only(self, status: int) -> None:
        client, _ = oauth(post=reply(status, {"access_token": TOKEN}))
        with pytest.raises(AuthError, match=f"HTTP {status}"):
            client.exchange_code("c")

    def test_an_answer_that_is_not_json_is_refused(self) -> None:
        client, _ = oauth(post=reply(200, bad_json=True))
        with pytest.raises(AuthError):
            client.exchange_code("c")

    @pytest.mark.parametrize("body", [[], "text", 5, None])
    def test_an_answer_that_is_not_an_object_is_refused(self, body: Any) -> None:
        client, _ = oauth(post=reply(200, body))
        with pytest.raises(AuthError):
            client.exchange_code("c")

    @pytest.mark.parametrize(
        "token",
        [None, "", 123, ["x"], "has space", "line\nbreak", "semi;colon", "a" * 513, "<script>"],
    )
    def test_a_token_that_is_not_a_plain_token_is_refused(self, token: Any) -> None:
        client, _ = oauth(post=reply(200, {"access_token": token}))
        with pytest.raises(AuthError, match="usable access token"):
            client.exchange_code("c")

    @pytest.mark.parametrize(
        "failure", [requests.ConnectionError("down"), requests.Timeout("slow")]
    )
    def test_a_network_failure_is_a_plain_message_without_details(self, failure: Exception) -> None:
        client, _ = oauth(post=failure)
        with pytest.raises(AuthError, match="Could not reach GitHub") as caught:
            client.exchange_code("c")
        assert SECRET not in str(caught.value)
        assert "down" not in str(caught.value)


class TestFetchIdentity:
    GOOD = {
        "id": 583231,
        "login": "octocat",
        "name": "The Octocat",
        "avatar_url": "https://avatars.githubusercontent.com/u/583231",
    }

    def test_it_reads_who_signed_in(self) -> None:
        client, http = oauth(get=reply(200, self.GOOD))
        who = client.fetch_identity(TOKEN)
        assert (who.github_id, who.login, who.name) == (583231, "octocat", "The Octocat")
        assert who.avatar_url == "https://avatars.githubusercontent.com/u/583231"

        args, kwargs = http.get.call_args
        assert args[0] == "https://api.github.com/user"
        assert kwargs["headers"]["Authorization"] == f"Bearer {TOKEN}"
        assert kwargs["timeout"] == (5, 10)

    def test_the_token_is_not_put_in_the_address(self) -> None:
        client, http = oauth(get=reply(200, self.GOOD))
        client.fetch_identity(TOKEN)
        assert TOKEN not in http.get.call_args.args[0]

    def test_a_missing_name_and_avatar_are_fine(self) -> None:
        client, _ = oauth(get=reply(200, {"id": 7, "login": "bob", "name": None}))
        who = client.fetch_identity(TOKEN)
        assert (who.name, who.avatar_url) == (None, None)

    def test_a_blank_name_becomes_none_and_a_long_one_is_cut(self) -> None:
        client, _ = oauth(get=reply(200, {"id": 7, "login": "bob", "name": "   "}))
        assert client.fetch_identity(TOKEN).name is None
        client, _ = oauth(get=reply(200, {"id": 7, "login": "bob", "name": "x" * 1000}))
        assert len(client.fetch_identity(TOKEN).name or "") == MAX_NAME_CHARS

    @pytest.mark.parametrize(
        "avatar",
        ["http://insecure.example/a.png", "javascript:alert(1)", "https://x/" + "a" * 600, 5],
    )
    def test_an_avatar_that_is_not_a_short_https_address_is_dropped(self, avatar: Any) -> None:
        client, _ = oauth(get=reply(200, {"id": 7, "login": "bob", "avatar_url": avatar}))
        assert client.fetch_identity(TOKEN).avatar_url is None

    @pytest.mark.parametrize("bad_id", [None, 0, -5, "7", 7.5, True, [7]])
    def test_an_account_without_a_proper_numeric_id_is_refused(self, bad_id: Any) -> None:
        client, _ = oauth(get=reply(200, {"id": bad_id, "login": "bob"}))
        with pytest.raises(AuthError, match="valid id"):
            client.fetch_identity(TOKEN)

    @pytest.mark.parametrize(
        "login",
        [None, "", "-leading", "has space", "semi;colon", "a" * 40, "<b>", "../etc", "ünï", 5],
    )
    def test_an_account_with_an_odd_username_is_refused(self, login: Any) -> None:
        client, _ = oauth(get=reply(200, {"id": 7, "login": login}))
        with pytest.raises(AuthError, match="valid username"):
            client.fetch_identity(TOKEN)

    @pytest.mark.parametrize("login", ["a", "octocat", "my-name-1", "A" * 39])
    def test_ordinary_usernames_are_accepted(self, login: str) -> None:
        client, _ = oauth(get=reply(200, {"id": 7, "login": login}))
        assert client.fetch_identity(TOKEN).login == login

    @pytest.mark.parametrize("status", [401, 403, 404, 500])
    def test_an_http_error_is_reported_by_number_only(self, status: int) -> None:
        client, _ = oauth(get=reply(status, {"message": "TOKEN-DETAIL"}))
        with pytest.raises(AuthError, match=f"HTTP {status}") as caught:
            client.fetch_identity(TOKEN)
        assert "TOKEN-DETAIL" not in str(caught.value)

    def test_the_token_never_appears_in_an_error(self) -> None:
        for answer in (
            reply(401, {}),
            reply(200, bad_json=True),
            reply(200, {"id": 0, "login": "x"}),
        ):
            client, _ = oauth(get=answer)
            with pytest.raises(AuthError) as caught:
                client.fetch_identity(TOKEN)
            assert TOKEN not in str(caught.value)

    def test_a_network_failure_is_a_plain_message(self) -> None:
        client, _ = oauth(get=requests.ConnectionError(f"failed for token {TOKEN}"))
        with pytest.raises(AuthError, match="Could not reach GitHub") as caught:
            client.fetch_identity(TOKEN)
        assert TOKEN not in str(caught.value)
