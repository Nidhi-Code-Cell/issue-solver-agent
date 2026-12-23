"""Application settings loaded from environment variables and an optional ``.env`` file."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Dummy values shipped in .env.example, e.g. "sk-ant-your_key_here" or "ghp_your_token_here".
_PLACEHOLDER = re.compile(r"your[_-]|_here\b|changeme|placeholder", re.IGNORECASE)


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

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: Any) -> Any:
        return value.upper() if isinstance(value, str) else value


@lru_cache
def get_settings() -> Settings:
    """Return the cached process-wide settings instance."""
    return Settings()
