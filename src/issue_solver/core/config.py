"""Application settings loaded from environment variables and an optional ``.env`` file."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from issue_solver.core.allowlist import Allowlist, parse_allowlist
from issue_solver.core.crypto import is_valid_key

# Dummy values shipped in .env.example, e.g. "sk-ant-your_key_here" or "ghp_your_token_here".
_PLACEHOLDER = re.compile(r"your[_-]|_here\b|changeme|placeholder", re.IGNORECASE)
# A browser origin is scheme + host (+ port): no path, query or wildcard.
_ORIGIN = re.compile(r"https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?")
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "[::1]"})
# GitHub OAuth scopes are lower-case words, ``:`` and ``_``, separated by spaces or commas.
_SCOPE = re.compile(r"[a-z:_]+(?:[ ,]+[a-z:_]+)*")
CALLBACK_PATH = "/auth/callback"
# A Docker runtime name: "runsc" (gVisor), "kata", "runc"...
_RUNTIME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
# A folder on the Docker host: absolute on Linux/macOS ("/srv/work") or Windows ("C:\work").
_HOST_PATH = re.compile(r"(?:/|[A-Za-z]:[\\/])[^\x00\r\n]+")


def _check_host_directory(value: str, name: str) -> str:
    """A plain, absolute folder path, written the way the Docker host writes it."""
    path = value.strip()
    if _HOST_PATH.fullmatch(path) is None:
        raise ValueError(f"{name} must be an absolute folder path such as /srv/issue-solver")
    if ".." in re.split(r"[\\/]+", path):
        raise ValueError(f"{name} must not contain '..'")
    trimmed = path.rstrip("/\\")
    if not trimmed or re.fullmatch(r"[A-Za-z]:", trimmed):
        raise ValueError(f"{name} must be a folder, not the root of a drive")
    return trimmed


def _check_url(value: str, name: str) -> str:
    """http(s) with a host. Plain http is only for this machine; anything else must be https."""
    parts = urlsplit(value)
    host = parts.hostname or ""
    if parts.scheme not in {"http", "https"} or not host or parts.username or parts.password:
        raise ValueError(f"{name} must be a full http(s) address such as https://example.com")
    if parts.scheme == "http" and host not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError(f"{name} must use https (plain http is only allowed for localhost)")
    if parts.query or parts.fragment:
        raise ValueError(f"{name} must not contain a query or fragment")
    return value


def looks_like_placeholder(value: str) -> bool:
    """True for template values that were never replaced with a real secret."""
    return _PLACEHOLDER.search(value) is not None


class Settings(BaseSettings):
    """Typed configuration. Secrets are ``SecretStr`` so they never print in reprs."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # GitHub access (optional so unit tests need no credentials)
    github_token: SecretStr | None = None

    # LLM provider
    llm_provider: Literal["anthropic", "openai", "gemini"] = "gemini"
    # Blank means "use the default model for the chosen provider" (see agent/llm.py).
    llm_model: str | None = None
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None

    # Database & checkpointer
    database_url: str = "sqlite:///./data/issue_solver.db"
    checkpoint_db_path: Path = Path("./data/checkpoints.db")

    # Docker sandbox
    sandbox_image: str = "issue-solver-sandbox:latest"
    sandbox_timeout_seconds: int = Field(default=120, gt=0)
    sandbox_mem_limit: str = "512m"
    sandbox_cpu_nano: int = Field(default=1_000_000_000, gt=0)
    sandbox_pids_limit: int = Field(default=64, gt=0)

    # Optional install phase (TASK-017). It is the one place untrusted code gets network access,
    # so it is off unless an operator turns it on. Test runs never get network.
    sandbox_setup_enabled: bool = False
    sandbox_setup_timeout_seconds: int = Field(default=600, gt=0, le=3600)
    sandbox_setup_mem_limit: str = "1g"
    # Comma-separated extra images a run may choose (the default image is always allowed).
    allowed_sandbox_images: str = ""
    # Where WORKSPACE_ROOT is on the machine that runs Docker, if that differs from where this
    # process sees it. Needed when the API itself runs in a container: the Docker daemon resolves
    # a bind-mount source on the host, so the path inside the API container means nothing to it.
    sandbox_host_workspace_root: str | None = None

    # Web UI: browser origins allowed to call the API (comma separated). "*" is refused: it
    # would let any website you visit drive this API, and it cannot be combined with sign-in.
    cors_allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Sign-in. "local" (default) is single-user: no login, and the operator's GITHUB_TOKEN is used.
    # "github" makes every user sign in with GitHub, and runs use that user's own token.
    auth_mode: Literal["local", "github"] = "local"
    github_oauth_client_id: str | None = None
    github_oauth_client_secret: SecretStr | None = None
    # The least access that can open pull requests on public repositories.
    # Use "repo" to allow private ones.
    github_oauth_scope: str = "public_repo"
    # Where GitHub sends the browser back to; must equal the callback URL of the OAuth App.
    oauth_redirect_url: str | None = None
    # Where the browser is sent after signing in (the web UI).
    web_app_url: str = "http://localhost:5173"
    # Key that encrypts users' GitHub tokens in the database (see core/crypto.py).
    token_encryption_key: SecretStr | None = None
    session_ttl_hours: int = Field(default=24, gt=0, le=24 * 30)
    # Only change these to test against a stand-in for GitHub.
    github_oauth_base_url: str = "https://github.com"
    github_api_base_url: str = "https://api.github.com"

    # Who may sign in, and how much each person may do (TASK-023). This is all for
    # AUTH_MODE=github: in local mode there is one trusted operator and none of it applies.
    # Every number is "per minute", "at once" or "per day"; 0 switches that limit off.
    # Comma separated GitHub logins or ids (octocat, id:583231). Empty lets any GitHub account in.
    allowed_github_users: str = ""
    rate_limit_reads_per_minute: int = Field(default=300, ge=0, le=100_000)
    rate_limit_writes_per_minute: int = Field(default=20, ge=0, le=100_000)
    # Per client address, for the sign-in routes (there is no user yet to count).
    rate_limit_auth_per_minute: int = Field(default=30, ge=0, le=100_000)
    max_active_runs_per_user: int = Field(default=2, ge=0, le=1_000)
    max_runs_per_user_per_day: int = Field(default=20, ge=0, le=100_000)
    max_active_runs_total: int = Field(default=4, ge=0, le=1_000)
    # Largest request body the API reads. Every legitimate request is a few hundred bytes.
    max_request_bytes: int = Field(default=65_536, gt=0, le=10_000_000)
    # /docs, /redoc and /openapi.json. Turn off on a server that other people can reach.
    api_docs_enabled: bool = True
    # Docker runtime for the test containers, e.g. "runsc" (gVisor). Empty means Docker's default.
    sandbox_runtime: str | None = None

    # Agent defaults
    max_retries: int = Field(default=3, ge=1, le=10)
    workspace_root: Path = Path("./workspaces")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @field_validator(
        "github_token",
        "anthropic_api_key",
        "openai_api_key",
        "gemini_api_key",
        "llm_model",
        "github_oauth_client_id",
        "github_oauth_client_secret",
        "oauth_redirect_url",
        "token_encryption_key",
        "sandbox_host_workspace_root",
        "sandbox_runtime",
        mode="before",
    )
    @classmethod
    def _empty_secret_to_none(cls, value: Any) -> Any:
        """Treat blank values such as ``OPENAI_API_KEY=`` or ``LLM_MODEL=`` as unset."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("sandbox_runtime")
    @classmethod
    def _runtime_must_be_a_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if _RUNTIME.fullmatch(value.strip()) is None:
            raise ValueError("SANDBOX_RUNTIME must be a runtime name such as runsc or kata")
        return value.strip()

    @field_validator("allowed_github_users")
    @classmethod
    def _allowlist_must_be_readable(cls, value: str) -> str:
        try:
            parse_allowlist(value)
        except ValueError as exc:
            raise ValueError(f"ALLOWED_GITHUB_USERS: {exc}") from exc
        return value

    @property
    def allowlist(self) -> Allowlist:
        """The accounts allowed to sign in (open to everyone when the setting is empty)."""
        return parse_allowlist(self.allowed_github_users)

    @field_validator("sandbox_host_workspace_root")
    @classmethod
    def _host_root_must_be_a_folder(cls, value: str | None) -> str | None:
        return (
            None if value is None else _check_host_directory(value, "SANDBOX_HOST_WORKSPACE_ROOT")
        )

    @field_validator("github_oauth_scope")
    @classmethod
    def _scope_must_be_plain(cls, value: str) -> str:
        if _SCOPE.fullmatch(value.strip()) is None:
            raise ValueError(
                "GITHUB_OAUTH_SCOPE must be GitHub scope names such as public_repo or repo"
            )
        return value.strip()

    @field_validator("web_app_url", "oauth_redirect_url")
    @classmethod
    def _addresses_must_be_urls(cls, value: str | None, info: Any) -> str | None:
        return None if value is None else _check_url(value, info.field_name.upper())

    @field_validator("github_oauth_base_url", "github_api_base_url")
    @classmethod
    def _provider_addresses_must_be_urls(cls, value: str, info: Any) -> str:
        return _check_url(value, info.field_name.upper()).rstrip("/")

    @model_validator(mode="after")
    def _github_mode_needs_its_settings(self) -> "Settings":
        """Refuse to start half-configured: a sign-in that only half works is worse than none."""
        if self.auth_mode != "github":
            return self
        missing = [
            name
            for name, value in (
                ("GITHUB_OAUTH_CLIENT_ID", self.github_oauth_client_id),
                ("GITHUB_OAUTH_CLIENT_SECRET", self.github_oauth_client_secret),
                ("OAUTH_REDIRECT_URL", self.oauth_redirect_url),
                ("TOKEN_ENCRYPTION_KEY", self.token_encryption_key),
            )
            if value is None
        ]
        if missing:
            raise ValueError(f"AUTH_MODE=github needs these settings in .env: {', '.join(missing)}")
        assert self.token_encryption_key is not None and self.oauth_redirect_url is not None
        if not is_valid_key(self.token_encryption_key.get_secret_value()):
            raise ValueError(
                "TOKEN_ENCRYPTION_KEY is not a valid key. Create one with: "
                "python -c 'from issue_solver.core.crypto import generate_key; "
                "print(generate_key())'"
            )
        if not self.oauth_redirect_url.endswith(CALLBACK_PATH):
            raise ValueError(f"OAUTH_REDIRECT_URL must end with {CALLBACK_PATH}")
        return self

    @property
    def cookie_secure(self) -> bool:
        """Cookies are marked Secure whenever the API is reached over https."""
        return bool(self.oauth_redirect_url and self.oauth_redirect_url.startswith("https://"))

    @property
    def api_origin(self) -> str | None:
        """The origin the API itself is served from (taken from the OAuth callback address)."""
        if not self.oauth_redirect_url:
            return None
        parts = urlsplit(self.oauth_redirect_url)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def trusted_origins(self) -> frozenset[str]:
        """Origins whose requests may change data on behalf of a signed-in user."""
        origins = set(self.cors_origins)
        if self.api_origin:
            origins.add(self.api_origin)  # the API's own pages (such as /docs)
        return frozenset(origins)

    @field_validator("cors_allowed_origins")
    @classmethod
    def _origins_must_be_plain(cls, value: str) -> str:
        for origin in (part.strip() for part in value.split(",")):
            if origin and _ORIGIN.fullmatch(origin) is None:
                raise ValueError(
                    f"CORS_ALLOWED_ORIGINS entry {origin!r} must look like "
                    "https://example.com or http://localhost:5173 (no wildcard, path or slash)"
                )
        return value

    @property
    def cors_origins(self) -> list[str]:
        """The configured origins, without blanks or duplicates, in the order given."""
        origins = (part.strip() for part in self.cors_allowed_origins.split(","))
        return list(dict.fromkeys(origin for origin in origins if origin))

    @property
    def allowed_images(self) -> frozenset[str]:
        """Every image a run may use: the built-in one plus the configured extras."""
        extras = (name.strip() for name in self.allowed_sandbox_images.split(","))
        return frozenset({self.sandbox_image, *(name for name in extras if name)})

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: Any) -> Any:
        return value.upper() if isinstance(value, str) else value


@lru_cache
def get_settings() -> Settings:
    """Return the cached process-wide settings instance."""
    return Settings()
