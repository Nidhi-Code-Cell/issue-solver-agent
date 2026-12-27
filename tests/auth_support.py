"""Shared pieces for the sign-in tests: settings for ``github`` mode, a fake GitHub, helpers.

GitHub itself is never contacted. ``FakeGitHub`` replaces the OAuth client on the running app.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi.testclient import TestClient

from api_support import make_settings
from issue_solver.core.config import Settings
from issue_solver.core.crypto import generate_key
from issue_solver.core.exceptions import AuthError
from issue_solver.github.oauth import GitHubIdentity

WEB_ORIGIN = "http://localhost:5173"
API_ORIGIN = "http://localhost:8000"
CALLBACK = f"{API_ORIGIN}/auth/callback"
WEB_URL = "http://localhost:5173"
ENCRYPTION_KEY = generate_key()


def github_settings(tmp_path: Path, **overrides: Any) -> Settings:
    """Settings with sign-in on and everything it needs, ready to pass to ``make_api``."""
    values: dict[str, Any] = {
        "auth_mode": "github",
        "github_oauth_client_id": "client-id-123",
        "github_oauth_client_secret": "client-secret-xyz",
        "oauth_redirect_url": CALLBACK,
        "web_app_url": WEB_URL,
        "token_encryption_key": ENCRYPTION_KEY,
        "cors_allowed_origins": WEB_ORIGIN,
    }
    values.update(overrides)
    return make_settings(tmp_path, **values)


@dataclass
class FakeGitHub:
    """Stands in for ``GitHubOAuth``. A sign-in ``code`` is simply the name of an account."""

    accounts: dict[str, GitHubIdentity] = field(default_factory=dict)
    exchanged: list[str] = field(default_factory=list)
    identity_lookups: list[str] = field(default_factory=list)
    fail_exchange_for: set[str] = field(default_factory=set)
    fail_identity_for: set[str] = field(default_factory=set)

    def add(
        self, code: str, github_id: int, login: str | None = None, name: str | None = None
    ) -> None:
        self.accounts[code] = GitHubIdentity(
            github_id=github_id, login=login or code, name=name, avatar_url=None
        )

    def authorize_url(self, state: str) -> str:
        return f"https://github.test/login/oauth/authorize?state={state}"

    def token_for(self, code: str) -> str:
        return f"gho_secret_token_of_{code}"

    def exchange_code(self, code: str) -> str:
        self.exchanged.append(code)
        if code in self.fail_exchange_for or code not in self.accounts:
            raise AuthError("GitHub refused the sign-in.")
        return self.token_for(code)

    def fetch_identity(self, token: str) -> GitHubIdentity:
        code = token.removeprefix("gho_secret_token_of_")
        self.identity_lookups.append(code)
        if code in self.fail_identity_for:
            raise AuthError("GitHub would not say who signed in (HTTP 401).")
        return self.accounts[code]


def install_fake_github(client: TestClient, *codes: str) -> FakeGitHub:
    """Put a ``FakeGitHub`` knowing the given account names (ids 1, 2, ...) on the running app."""
    fake = FakeGitHub()
    for number, code in enumerate(codes, start=1):
        fake.add(code, github_id=number)
    client.app.state.github_oauth = fake  # type: ignore[attr-defined]
    return fake


def web_client(
    client: TestClient, origin: str | None = WEB_ORIGIN, base_url: str = "http://testserver"
) -> TestClient:
    """A second browser (its own cookie jar) talking to the same running app.

    It is not entered as a context, so the app's start-up is not run a second time. Pass an
    ``https://`` ``base_url`` for a browser that will send ``Secure`` cookies back.
    """
    other = TestClient(client.app, base_url=base_url)  # type: ignore[arg-type]
    if origin is not None:
        other.headers["Origin"] = origin
    return other


def start_login(client: TestClient) -> tuple[httpx.Response, str]:
    """``GET /auth/login``; returns the response and the ``state`` it asked GitHub to echo back."""
    response = client.get("/auth/login", follow_redirects=False)
    query = parse_qs(urlsplit(response.headers.get("location", "")).query)
    return response, query.get("state", [""])[0]


def sign_in(client: TestClient, code: str) -> httpx.Response:
    """The whole browser round trip for account ``code``: login, GitHub, callback."""
    _, state = start_login(client)
    return client.get(
        "/auth/callback", params={"code": code, "state": state}, follow_redirects=False
    )


def set_cookies(response: httpx.Response) -> list[str]:
    return response.headers.get_list("set-cookie")


def cookie_named(response: httpx.Response, name: str) -> str | None:
    """The full ``Set-Cookie`` line for ``name``, if the response sets one."""
    for line in set_cookies(response):
        if line.startswith(f"{name}="):
            return line
    return None


def cookie_value(response: httpx.Response, name: str) -> str | None:
    line = cookie_named(response, name)
    return None if line is None else line.split(";", 1)[0].split("=", 1)[1]
