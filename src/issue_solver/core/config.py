"""Application settings loaded from environment variables and an optional ``.env`` file."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Dummy values shipped in .env.example, e.g. "sk-ant-your_key_here" or "ghp_your_token_here".
_PLACEHOLDER = re.compile(r"your[_-]|_here\b|changeme|placeholder", re.IGNORECASE)
# A browser origin is scheme + host (+ port): no path, query or wildcard.
_ORIGIN = re.compile(r"https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?")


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

    # Web UI: browser origins allowed to call the API (comma separated). "*" is refused: it
    # would let any website you visit drive this API, and it cannot be combined with sign-in.
    cors_allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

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
        mode="before",
    )
    @classmethod
    def _empty_secret_to_none(cls, value: Any) -> Any:
        """Treat blank values such as ``OPENAI_API_KEY=`` or ``LLM_MODEL=`` as unset."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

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
