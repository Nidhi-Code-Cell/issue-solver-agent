"""Provider-agnostic chat model factory (Anthropic, OpenAI or Gemini, chosen by configuration)."""

import re

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from issue_solver.core.config import Settings
from issue_solver.core.exceptions import LLMConfigurationError

# Limits keep a run from stalling or running up cost.
DEFAULT_MAX_TOKENS = 8192
DEFAULT_TIMEOUT_SECONDS = 120.0
DEFAULT_MAX_RETRIES = 2
# Anthropic and OpenAI are pinned to deterministic output, which suits patch generation.
# Gemini keeps Google's own default temperature: recent Gemini models are tuned for it.
DEFAULT_TEMPERATURE = 0.0

# Used when LLM_MODEL is blank. Model names change often, so set LLM_MODEL to override.
DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-4-6",
    "openai": "gpt-4o",
    "gemini": "gemini-3.5-flash-lite",  # has a free tier in Google AI Studio
}

_KEY_ENV_NAMES = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
}
# Dummy values such as "sk-ant-your_key_here" or "your_gemini_key_here" from .env.example.
_PLACEHOLDER = re.compile(r"your[_-]|_here\b|changeme|placeholder", re.IGNORECASE)
# Model-name prefixes that clearly belong to one provider (to catch a forgotten LLM_MODEL).
_MODEL_FAMILIES = (
    ("claude", "anthropic"),
    ("gemini", "gemini"),
    ("models/gemini", "gemini"),
    ("gpt-", "openai"),
)


def _require_api_key(provider: str, key: SecretStr | None) -> SecretStr:
    """Fail early and clearly instead of with an opaque authentication error mid-run."""
    env_name = _KEY_ENV_NAMES[provider]
    if key is None or not key.get_secret_value().strip():
        raise LLMConfigurationError(
            f"LLM_PROVIDER is '{provider}' but {env_name} is not set. Add it to your .env file."
        )
    if _PLACEHOLDER.search(key.get_secret_value()):
        raise LLMConfigurationError(
            f"{env_name} still contains a placeholder value. "
            "Replace it with your real API key in .env."
        )
    return key


def _resolve_model(provider: str, configured: str | None) -> str:
    """Use LLM_MODEL if set, else the provider default; reject another provider's model name."""
    model = (configured or "").strip() or DEFAULT_MODELS[provider]
    lowered = model.lower()
    for prefix, family in _MODEL_FAMILIES:
        if lowered.startswith(prefix) and family != provider:
            raise LLMConfigurationError(
                f"LLM_MODEL '{model}' is a {family} model but LLM_PROVIDER is '{provider}'. "
                f"Change LLM_PROVIDER, or set LLM_MODEL to a {provider} model "
                f"(for example '{DEFAULT_MODELS[provider]}'), or leave LLM_MODEL blank."
            )
    return model


def get_chat_model(settings: Settings | None = None) -> BaseChatModel:
    """Build the chat model for ``settings.llm_provider`` using ``settings.llm_model``.

    The key is always passed explicitly, so the client never falls back to whatever happens
    to be in the process environment, and it stays a ``SecretStr`` (hidden from reprs/logs).
    """
    settings = settings or Settings()
    provider = settings.llm_provider
    if provider not in DEFAULT_MODELS:
        raise LLMConfigurationError(f"Unsupported LLM provider: {provider!r}")
    model = _resolve_model(provider, settings.llm_model)

    if provider == "anthropic":
        return ChatAnthropic(  # type: ignore[call-arg]
            model=model,
            api_key=_require_api_key(provider, settings.anthropic_api_key),
            temperature=DEFAULT_TEMPERATURE,
            max_tokens=DEFAULT_MAX_TOKENS,
            timeout=DEFAULT_TIMEOUT_SECONDS,
            max_retries=DEFAULT_MAX_RETRIES,
        )
    if provider == "openai":
        return ChatOpenAI(
            model=model,
            api_key=_require_api_key(provider, settings.openai_api_key),
            temperature=DEFAULT_TEMPERATURE,
            max_completion_tokens=DEFAULT_MAX_TOKENS,
            timeout=DEFAULT_TIMEOUT_SECONDS,
            max_retries=DEFAULT_MAX_RETRIES,
        )
    return ChatGoogleGenerativeAI(
        model=model,
        google_api_key=_require_api_key(provider, settings.gemini_api_key),
        max_output_tokens=DEFAULT_MAX_TOKENS,
        timeout=DEFAULT_TIMEOUT_SECONDS,
        max_retries=DEFAULT_MAX_RETRIES,
    )
