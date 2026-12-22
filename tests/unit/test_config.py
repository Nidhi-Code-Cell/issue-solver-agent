from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from issue_solver.core.config import Settings, get_settings

ENV_VARS = [
    "GITHUB_TOKEN",
    "LLM_PROVIDER",
    "LLM_MODEL",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "DATABASE_URL",
    "CHECKPOINT_DB_PATH",
    "SANDBOX_IMAGE",
    "SANDBOX_TIMEOUT_SECONDS",
    "SANDBOX_MEM_LIMIT",
    "SANDBOX_CPU_NANO",
    "SANDBOX_PIDS_LIMIT",
    "MAX_RETRIES",
    "WORKSPACE_ROOT",
    "LOG_LEVEL",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def test_defaults_load_without_optional_keys() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.github_token is None
    assert settings.anthropic_api_key is None
    assert settings.openai_api_key is None
    assert settings.llm_provider == "gemini"
    assert settings.llm_model is None
    assert settings.gemini_api_key is None
    assert settings.database_url == "sqlite:///./data/issue_solver.db"
    assert settings.sandbox_image == "issue-solver-sandbox:latest"
    assert settings.sandbox_timeout_seconds == 120
    assert settings.max_retries == 3
    assert settings.workspace_root == Path("./workspaces")


def test_env_vars_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_RETRIES", "5")
    monkeypatch.setenv("SANDBOX_TIMEOUT_SECONDS", "30")
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("WORKSPACE_ROOT", "/tmp/ws")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.max_retries == 5
    assert settings.sandbox_timeout_seconds == 30
    assert settings.llm_provider == "openai"
    assert settings.workspace_root == Path("/tmp/ws")


def test_dotenv_file_overrides_defaults(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "GITHUB_TOKEN=ghp_testtoken\nMAX_RETRIES=7\nOPENAI_API_KEY=\nLOG_LEVEL=debug\n",
        encoding="utf-8",
    )

    settings = Settings(_env_file=env_file)  # type: ignore[call-arg]

    assert isinstance(settings.github_token, SecretStr)
    assert settings.github_token.get_secret_value() == "ghp_testtoken"
    assert settings.max_retries == 7
    assert settings.openai_api_key is None
    assert settings.log_level == "DEBUG"


def test_secrets_are_not_exposed_in_repr() -> None:
    settings = Settings(_env_file=None, github_token="ghp_secret")  # type: ignore[call-arg]

    assert "ghp_secret" not in repr(settings)


@pytest.mark.parametrize("value", [0, -1])
def test_non_positive_sandbox_timeout_is_rejected(value: int) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, sandbox_timeout_seconds=value)  # type: ignore[call-arg]


@pytest.mark.parametrize("value", [0, 11])
def test_max_retries_out_of_range_is_rejected(value: int) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, max_retries=value)  # type: ignore[call-arg]


def test_invalid_llm_provider_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_provider="bogus")  # type: ignore[call-arg]


def test_get_settings_is_cached() -> None:
    get_settings.cache_clear()
    assert get_settings() is get_settings()
    get_settings.cache_clear()
