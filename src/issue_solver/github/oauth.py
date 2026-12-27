"""GitHub's OAuth web flow: the sign-in address, the code exchange, and who signed in.

Everything GitHub sends back is treated as untrusted input and checked before use. Error messages
say what went wrong in plain words; they never contain a token, a code or GitHub's response body.
"""

import logging
import re
from dataclasses import dataclass
from urllib.parse import urlencode

import requests

from issue_solver.core.config import Settings
from issue_solver.core.exceptions import AuthError

logger = logging.getLogger(__name__)

# (connect, read) seconds. Sign-in must not hang if GitHub is slow.
TIMEOUT = (5, 10)
_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
_TOKEN = re.compile(r"[A-Za-z0-9_\-.]{1,512}")
MAX_NAME_CHARS = 256
MAX_AVATAR_CHARS = 512


@dataclass(frozen=True)
class GitHubIdentity:
    """Who GitHub says signed in. ``github_id`` is the stable key; ``login`` can change."""

    github_id: int
    login: str
    name: str | None
    avatar_url: str | None


class GitHubOAuth:
    """The three calls of the OAuth web flow."""

    def __init__(self, settings: Settings, http: requests.Session | None = None) -> None:
        if not settings.github_oauth_client_id or settings.github_oauth_client_secret is None:
            raise AuthError("GitHub sign-in is not configured on this server.")
        self._client_id = settings.github_oauth_client_id
        self._client_secret = settings.github_oauth_client_secret
        self._redirect_uri = settings.oauth_redirect_url or ""
        self._scope = settings.github_oauth_scope
        self._login_base = settings.github_oauth_base_url
        self._api_base = settings.github_api_base_url
        self._http = http or requests.Session()

    def authorize_url(self, state: str) -> str:
        """Where to send the browser so the user can allow access."""
        query = urlencode(
            {
                "client_id": self._client_id,
                "redirect_uri": self._redirect_uri,
                "scope": self._scope,
                "state": state,
                "allow_signup": "true",
            }
        )
        return f"{self._login_base}/login/oauth/authorize?{query}"

    def exchange_code(self, code: str) -> str:
        """Trade the one-time ``code`` from the callback for the user's access token."""
        try:
            response = self._http.post(
                f"{self._login_base}/login/oauth/access_token",
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret.get_secret_value(),
                    "code": code,
                    "redirect_uri": self._redirect_uri,
                },
                headers={"Accept": "application/json"},
                timeout=TIMEOUT,
            )
        except requests.RequestException as exc:
            logger.warning("GitHub token exchange failed: %s", type(exc).__name__)
            raise AuthError("Could not reach GitHub to finish signing in. Try again.") from exc

        body = _json_object(response)
        if response.status_code != 200 or body is None:
            raise AuthError(f"GitHub refused the sign-in (HTTP {response.status_code}).")
        if "error" in body:
            if body.get("error") == "bad_verification_code":
                raise AuthError("The sign-in code expired or was already used. Start again.")
            raise AuthError("GitHub refused the sign-in.")
        token = body.get("access_token")
        if not isinstance(token, str) or _TOKEN.fullmatch(token) is None:
            raise AuthError("GitHub did not return a usable access token.")
        return token

    def fetch_identity(self, token: str) -> GitHubIdentity:
        """Ask GitHub who owns ``token``."""
        try:
            response = self._http.get(
                f"{self._api_base}/user",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
                timeout=TIMEOUT,
            )
        except requests.RequestException as exc:
            logger.warning("GitHub identity lookup failed: %s", type(exc).__name__)
            raise AuthError("Could not reach GitHub to finish signing in. Try again.") from exc

        body = _json_object(response)
        if response.status_code != 200 or body is None:
            raise AuthError(f"GitHub would not say who signed in (HTTP {response.status_code}).")
        return _identity(body)


def _json_object(response: requests.Response) -> dict[str, object] | None:
    try:
        body = response.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _identity(body: dict[str, object]) -> GitHubIdentity:
    github_id = body.get("id")
    login = body.get("login")
    if isinstance(github_id, bool) or not isinstance(github_id, int) or github_id < 1:
        raise AuthError("GitHub returned an account without a valid id.")
    if not isinstance(login, str) or _LOGIN.fullmatch(login) is None:
        raise AuthError("GitHub returned an account without a valid username.")
    name = body.get("name")
    avatar = body.get("avatar_url")
    return GitHubIdentity(
        github_id=github_id,
        login=login,
        name=name.strip()[:MAX_NAME_CHARS] or None if isinstance(name, str) else None,
        # Shown as an image later, so only a plain https address is accepted.
        avatar_url=avatar
        if isinstance(avatar, str)
        and avatar.startswith("https://")
        and len(avatar) <= MAX_AVATAR_CHARS
        else None,
    )
