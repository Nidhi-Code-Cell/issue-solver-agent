from pathlib import Path

import pytest
from langchain_anthropic import ChatAnthropic
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI

from issue_solver.agent.llm import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODELS,
    DEFAULT_TIMEOUT_SECONDS,
    get_chat_model,
)
from issue_solver.agent.prompts import DiagnosisPlan, FailureAnalysis, PatchProposal
from issue_solver.core.config import Settings
from issue_solver.core.exceptions import LLMConfigurationError

ANTHROPIC_KEY = "sk-ant-api03-REALLOOKINGKEY123456"
OPENAI_KEY = "sk-proj-REALLOOKINGKEY123456"
GEMINI_KEY = "AIzaSyREALLOOKINGKEY1234567890abcdef"


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


def test_anthropic_provider_builds_chat_anthropic() -> None:
    model = get_chat_model(_settings(llm_provider="anthropic", anthropic_api_key=ANTHROPIC_KEY))

    assert isinstance(model, ChatAnthropic)
    assert model.model == "claude-sonnet-4-6"
    assert model.temperature == 0.0
    assert model.max_tokens == DEFAULT_MAX_TOKENS
    assert model.default_request_timeout == DEFAULT_TIMEOUT_SECONDS
    assert model.max_retries == DEFAULT_MAX_RETRIES


def test_openai_provider_builds_chat_openai() -> None:
    model = get_chat_model(
        _settings(llm_provider="openai", llm_model="gpt-4o", openai_api_key=OPENAI_KEY)
    )

    assert isinstance(model, ChatOpenAI)
    assert model.model_name == "gpt-4o"
    assert model.temperature == 0.0
    assert model.max_tokens == DEFAULT_MAX_TOKENS
    assert model.request_timeout == DEFAULT_TIMEOUT_SECONDS
    assert model.max_retries == DEFAULT_MAX_RETRIES


def test_openai_uses_max_completion_tokens_in_requests() -> None:
    model = get_chat_model(_settings(llm_provider="openai", openai_api_key=OPENAI_KEY))

    assert isinstance(model, ChatOpenAI)
    assert "max_completion_tokens" in model._default_params
    assert "max_tokens" not in model._default_params


def test_model_name_comes_from_settings() -> None:
    model = get_chat_model(
        _settings(
            llm_provider="anthropic",
            anthropic_api_key=ANTHROPIC_KEY,
            llm_model="  claude-haiku-4  ",
        )
    )

    assert isinstance(model, ChatAnthropic)
    assert model.model == "claude-haiku-4"


@pytest.mark.parametrize(
    ("provider", "expected_name"),
    [
        ("anthropic", "ANTHROPIC_API_KEY"),
        ("openai", "OPENAI_API_KEY"),
        ("gemini", "GEMINI_API_KEY"),
    ],
)
def test_missing_key_gives_actionable_error(provider: str, expected_name: str) -> None:
    with pytest.raises(LLMConfigurationError, match=expected_name):
        get_chat_model(_settings(llm_provider=provider))


def test_key_for_the_other_provider_is_not_used() -> None:
    settings = _settings(
        llm_provider="gemini", anthropic_api_key=ANTHROPIC_KEY, openai_api_key=OPENAI_KEY
    )

    with pytest.raises(LLMConfigurationError, match="GEMINI_API_KEY"):
        get_chat_model(settings)


@pytest.mark.parametrize(
    "placeholder",
    [
        "sk-ant-your_key_here",
        "sk-your-api-key",
        "YOUR_KEY",
        "your_gemini_key_here",
        "changeme",
        "placeholder-123",
    ],
)
def test_env_example_placeholders_are_rejected(placeholder: str) -> None:
    with pytest.raises(LLMConfigurationError, match="placeholder"):
        get_chat_model(_settings(llm_provider="anthropic", anthropic_api_key=placeholder))


def test_whitespace_only_key_is_rejected() -> None:
    with pytest.raises(LLMConfigurationError, match="not set"):
        get_chat_model(_settings(llm_provider="anthropic", anthropic_api_key="   "))


def test_provider_missing_from_the_factory_is_rejected() -> None:
    # Settings only allows known providers; model_copy skips validation to simulate a new
    # provider being added to Settings without being added to the factory.
    settings = _settings(anthropic_api_key=ANTHROPIC_KEY).model_copy(
        update={"llm_provider": "mistral"}
    )

    with pytest.raises(LLMConfigurationError, match="Unsupported LLM provider"):
        get_chat_model(settings)


def test_gemini_provider_builds_chat_google_generative_ai() -> None:
    model = get_chat_model(_settings(llm_provider="gemini", gemini_api_key=GEMINI_KEY))

    assert isinstance(model, ChatGoogleGenerativeAI)
    assert model.model == "gemini-3.5-flash-lite"
    assert model.max_output_tokens == DEFAULT_MAX_TOKENS
    assert model.timeout == DEFAULT_TIMEOUT_SECONDS
    assert model.max_retries == DEFAULT_MAX_RETRIES


def test_gemini_keeps_googles_default_temperature() -> None:
    model = get_chat_model(_settings(llm_provider="gemini", gemini_api_key=GEMINI_KEY))

    assert isinstance(model, ChatGoogleGenerativeAI)
    assert model.temperature is None  # not forced to 0 like the other providers


def test_gemini_key_is_hidden_from_repr() -> None:
    model = get_chat_model(_settings(llm_provider="gemini", gemini_api_key=GEMINI_KEY))

    assert GEMINI_KEY not in repr(model)


def test_gemini_model_name_can_be_overridden() -> None:
    model = get_chat_model(
        _settings(llm_provider="gemini", gemini_api_key=GEMINI_KEY, llm_model="gemini-3.5-pro")
    )

    assert isinstance(model, ChatGoogleGenerativeAI)
    assert model.model == "gemini-3.5-pro"


@pytest.mark.parametrize("provider", ["anthropic", "openai", "gemini"])
@pytest.mark.parametrize("blank", [None, "", "   "])
def test_blank_model_uses_the_provider_default(provider: str, blank: str | None) -> None:
    settings = _settings(
        llm_provider=provider,
        llm_model=blank,
        anthropic_api_key=ANTHROPIC_KEY,
        openai_api_key=OPENAI_KEY,
        gemini_api_key=GEMINI_KEY,
    )

    model = get_chat_model(settings)

    assert getattr(model, "model", None) == DEFAULT_MODELS[provider] or (
        getattr(model, "model_name", None) == DEFAULT_MODELS[provider]
    )


def test_blank_llm_model_in_env_file_is_treated_as_unset(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("LLM_PROVIDER=gemini\nLLM_MODEL=\nGEMINI_API_KEY=" + GEMINI_KEY + "\n")

    settings = Settings(_env_file=env_file)  # type: ignore[call-arg]

    assert settings.llm_model is None
    assert isinstance(get_chat_model(settings), ChatGoogleGenerativeAI)


@pytest.mark.parametrize(
    ("provider", "model", "family"),
    [
        ("gemini", "claude-sonnet-4-6", "anthropic"),
        ("gemini", "gpt-4o", "openai"),
        ("anthropic", "gemini-3.5-flash-lite", "gemini"),
        ("openai", "claude-sonnet-4-6", "anthropic"),
        ("anthropic", "models/gemini-3.5-pro", "gemini"),
    ],
)
def test_model_from_another_provider_is_rejected_with_a_fix(
    provider: str, model: str, family: str
) -> None:
    settings = _settings(
        llm_provider=provider,
        llm_model=model,
        anthropic_api_key=ANTHROPIC_KEY,
        openai_api_key=OPENAI_KEY,
        gemini_api_key=GEMINI_KEY,
    )

    with pytest.raises(LLMConfigurationError) as info:
        get_chat_model(settings)

    message = str(info.value)
    assert f"is a {family} model" in message
    assert "leave LLM_MODEL blank" in message
    assert DEFAULT_MODELS[provider] in message


def test_unknown_model_names_are_passed_through() -> None:
    model = get_chat_model(
        _settings(llm_provider="openai", openai_api_key=OPENAI_KEY, llm_model="o3-mini")
    )

    assert isinstance(model, ChatOpenAI)
    assert model.model_name == "o3-mini"


def test_keys_do_not_leak_into_reprs_or_error_messages() -> None:
    anthropic = get_chat_model(_settings(llm_provider="anthropic", anthropic_api_key=ANTHROPIC_KEY))
    openai = get_chat_model(_settings(llm_provider="openai", openai_api_key=OPENAI_KEY))

    assert ANTHROPIC_KEY not in repr(anthropic)
    assert OPENAI_KEY not in repr(openai)
    assert "sk-ant-your_key_here" not in repr(anthropic)
    with pytest.raises(LLMConfigurationError) as info:
        get_chat_model(
            _settings(llm_provider="anthropic", anthropic_api_key="sk-ant-your_key_here")
        )
    assert "sk-ant-your_key_here" not in str(info.value)


def test_default_settings_are_loaded_when_none_is_given(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", ANTHROPIC_KEY)
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")

    assert isinstance(get_chat_model(), ChatAnthropic)


@pytest.mark.parametrize("provider", ["anthropic", "openai", "gemini"])
def test_models_support_structured_output_for_every_schema(provider: str) -> None:
    settings = _settings(
        llm_provider=provider,
        anthropic_api_key=ANTHROPIC_KEY,
        openai_api_key=OPENAI_KEY,
        gemini_api_key=GEMINI_KEY,
    )
    model = get_chat_model(settings)

    for schema in (DiagnosisPlan, PatchProposal, FailureAnalysis):
        assert model.with_structured_output(schema) is not None
