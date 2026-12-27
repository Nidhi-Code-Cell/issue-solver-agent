"""Sign-in settings: the safe default, and refusing to start half-configured."""

from typing import Any

import pytest
from pydantic import ValidationError

from issue_solver.core.config import Settings
from issue_solver.core.crypto import generate_key

KEY = generate_key()
COMPLETE: dict[str, Any] = {
    "auth_mode": "github",
    "github_oauth_client_id": "id-1",
    "github_oauth_client_secret": "secret-1",
    "oauth_redirect_url": "https://agent.example.com/auth/callback",
    "token_encryption_key": KEY,
}


def make(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **{**COMPLETE, **overrides})  # type: ignore[call-arg]


class TestDefaults:
    def test_nothing_changes_unless_sign_in_is_asked_for(self) -> None:
        settings = Settings(_env_file=None)  # type: ignore[call-arg]
        assert settings.auth_mode == "local"
        assert settings.github_oauth_client_id is None
        assert settings.token_encryption_key is None
        assert settings.cookie_secure is False

    def test_the_default_scope_is_the_smallest_that_works(self) -> None:
        assert make().github_oauth_scope == "public_repo"

    def test_local_mode_needs_none_of_the_github_settings(self) -> None:
        assert Settings(_env_file=None, auth_mode="local").auth_mode == "local"  # type: ignore[call-arg]

    def test_the_session_lasts_a_day_by_default(self) -> None:
        assert make().session_ttl_hours == 24

    def test_the_web_app_defaults_to_the_dev_server(self) -> None:
        assert make().web_app_url == "http://localhost:5173"


class TestGithubModeNeedsItsSettings:
    def test_a_complete_configuration_is_accepted(self) -> None:
        assert make().auth_mode == "github"

    @pytest.mark.parametrize(
        ("field", "variable"),
        [
            ("github_oauth_client_id", "GITHUB_OAUTH_CLIENT_ID"),
            ("github_oauth_client_secret", "GITHUB_OAUTH_CLIENT_SECRET"),
            ("oauth_redirect_url", "OAUTH_REDIRECT_URL"),
            ("token_encryption_key", "TOKEN_ENCRYPTION_KEY"),
        ],
    )
    def test_a_missing_setting_is_named_in_the_error(self, field: str, variable: str) -> None:
        with pytest.raises(ValidationError, match=variable):
            make(**{field: None})

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_a_blank_setting_counts_as_missing(self, blank: str) -> None:
        with pytest.raises(ValidationError, match="GITHUB_OAUTH_CLIENT_ID"):
            make(github_oauth_client_id=blank)

    def test_every_missing_setting_is_listed_at_once(self) -> None:
        with pytest.raises(ValidationError) as caught:
            Settings(_env_file=None, auth_mode="github")  # type: ignore[call-arg]
        text = str(caught.value)
        for name in (
            "GITHUB_OAUTH_CLIENT_ID",
            "GITHUB_OAUTH_CLIENT_SECRET",
            "OAUTH_REDIRECT_URL",
            "TOKEN_ENCRYPTION_KEY",
        ):
            assert name in text

    @pytest.mark.parametrize("bad", ["not-a-key", "a" * 43 + "=", "A" * 43 + "=", KEY[:-3]])
    def test_a_broken_encryption_key_is_refused_with_the_command_to_make_one(
        self, bad: str
    ) -> None:
        with pytest.raises(ValidationError, match="generate_key"):
            make(token_encryption_key=bad)

    def test_the_redirect_address_must_end_with_the_callback_path(self) -> None:
        with pytest.raises(ValidationError, match="/auth/callback"):
            make(oauth_redirect_url="https://agent.example.com/somewhere")

    def test_the_error_never_shows_the_secret_values(self) -> None:
        with pytest.raises(ValidationError) as caught:
            make(token_encryption_key="not-a-key", github_oauth_client_secret="very-secret-value")
        assert "very-secret-value" not in str(caught.value)

    def test_secrets_do_not_appear_when_the_settings_are_printed(self) -> None:
        text = repr(make())
        assert "secret-1" not in text
        assert KEY not in text


class TestAddresses:
    @pytest.mark.parametrize(
        "bad",
        [
            "agent.example.com/auth/callback",
            "ftp://x.com/auth/callback",
            "http://agent.example.com/auth/callback",
        ],
    )
    def test_the_callback_must_be_a_full_https_address_unless_it_is_this_machine(
        self, bad: str
    ) -> None:
        with pytest.raises(ValidationError):
            make(oauth_redirect_url=bad)

    @pytest.mark.parametrize(
        "ok", ["http://localhost:8000/auth/callback", "http://127.0.0.1:8000/auth/callback"]
    )
    def test_plain_http_is_fine_for_local_development(self, ok: str) -> None:
        assert make(oauth_redirect_url=ok).oauth_redirect_url == ok

    @pytest.mark.parametrize(
        "bad",
        [
            "javascript:alert(1)",
            "https://user:pw@evil.example/",
            "https://example.com/?x=1",
            "https://example.com/#frag",
            "//example.com",
            "",
        ],
    )
    def test_the_web_app_address_cannot_be_anything_but_a_plain_web_address(self, bad: str) -> None:
        with pytest.raises(ValidationError):
            make(web_app_url=bad)

    def test_the_stand_in_for_github_must_also_be_https_or_local(self) -> None:
        with pytest.raises(ValidationError):
            make(github_api_base_url="http://evil.example")
        assert (
            make(github_api_base_url="http://127.0.0.1:9999/").github_api_base_url
            == "http://127.0.0.1:9999"
        )

    @pytest.mark.parametrize("bad", ["repo; rm -rf", "Repo", "repo<script>", "", "a,,b!"])
    def test_the_scope_must_be_scope_names(self, bad: str) -> None:
        with pytest.raises(ValidationError, match="GITHUB_OAUTH_SCOPE"):
            make(github_oauth_scope=bad)

    @pytest.mark.parametrize(
        "ok", ["repo", "public_repo", "read:user", "repo read:user", "repo,read:user"]
    )
    def test_ordinary_scopes_are_accepted(self, ok: str) -> None:
        assert make(github_oauth_scope=ok).github_oauth_scope == ok

    @pytest.mark.parametrize("hours", [0, -1, 24 * 30 + 1])
    def test_the_session_lifetime_has_sane_limits(self, hours: int) -> None:
        with pytest.raises(ValidationError):
            make(session_ttl_hours=hours)


class TestDerivedValues:
    def test_cookies_are_secure_over_https_only(self) -> None:
        assert make().cookie_secure is True
        assert make(oauth_redirect_url="http://localhost:8000/auth/callback").cookie_secure is False

    def test_the_api_origin_comes_from_the_callback(self) -> None:
        assert make().api_origin == "https://agent.example.com"
        assert (
            make(oauth_redirect_url="http://localhost:8000/auth/callback").api_origin
            == "http://localhost:8000"
        )

    def test_trusted_origins_are_the_web_app_origins_and_the_api_itself(self) -> None:
        settings = make(cors_allowed_origins="https://app.example.com, https://other.example.com")
        assert settings.trusted_origins == {
            "https://app.example.com",
            "https://other.example.com",
            "https://agent.example.com",
        }

    def test_nothing_is_trusted_by_default_in_local_mode_except_the_dev_server(self) -> None:
        settings = Settings(_env_file=None)  # type: ignore[call-arg]
        assert settings.trusted_origins == {"http://localhost:5173", "http://127.0.0.1:5173"}
