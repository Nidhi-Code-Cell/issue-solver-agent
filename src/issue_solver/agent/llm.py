"""Provider-agnostic chat model factory (Anthropic or OpenAI, chosen by configuration)."""

import re

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from issue_solver.core.config import Settings
from issue_solver.core.exceptions import LLMConfigurationError

# Deterministic output suits diagnosis and patch generation; limits keep a run from stalling.
DEFAULT_TEMPERATURE = 0.0
DEFAULT_MAX_TOKENS = 8192
DEFAULT_TIMEOUT_SECONDS = 120.0
DEFAULT_MAX_RETRIES = 2

_KEY_ENV_NAMES = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
# Matches the dummy values shipped in .env.example, e.g. "sk-ant-your_key_here".
_PLACEHOLDER = re.compile(r"your[_-]?(api[_-]?)?key|_here\b|changeme|placeholder", re.IGNORECASE)


def _require_api_key(provider: str, key: SecretStr | None) -> SecretStr:
    """Fail early and clearly instead of with an opaque authentication error mid-run."""
    env_name = _KEY_ENV_NAMES[provider]
    if key is None or not key.get_secret_value().strip():
        raise LLMConfigurationError(
            f"LLM_PROVIDER is '{provider}' but {env_name} is not set. Add it to your .env file."
        )
    if _PLACEHOLDER.search(key.get_secret_value()):
        raise LLMConfigurationError(
            f"{env_name} still contains the placeholder from .env.example. "
            "Replace it with your real API key in .env."
        )
    return key


def get_chat_model(settings: Settings | None = None) -> BaseChatModel:
    """Build the chat model for ``settings.llm_provider`` using ``settings.llm_model``.

    The key is always passed explicitly, so the client never falls back to whatever happens
    to be in the process environment, and it stays a ``SecretStr`` (hidden from reprs/logs).
    """
    settings = settings or Settings()
    provider = settings.llm_provider
    model = settings.llm_model.strip()
    if not model:
        raise LLMConfigurationError("LLM_MODEL must not be empty")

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
    raise LLMConfigurationError(f"Unsupported LLM provider: {provider!r}")
