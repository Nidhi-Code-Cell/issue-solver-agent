"""Structured JSON logging with automatic secret redaction."""

import json
import logging
import re
from collections.abc import Iterable
from datetime import UTC, datetime

from issue_solver.core.config import Settings

REDACTED = "***REDACTED***"

# Token shapes: GitHub classic (ghp_), fine-grained (github_pat_), the OAuth family (gho_ for a
# user, ghu_, ghs_, ghr_), OpenAI/Anthropic (sk-, sk-ant-).
_TOKEN_PATTERNS = (
    re.compile(r"github_pat_[A-Za-z0-9_]+"),
    re.compile(r"gh[pousr]_[A-Za-z0-9_]+"),
    re.compile(r"sk-[A-Za-z0-9_\-]+"),
)

# Attributes every LogRecord has; anything else was passed via ``extra=``.
_STANDARD_RECORD_ATTRS = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "taskName",
}

_HANDLER_MARKER = "_issue_solver_handler"


class SecretRedactor:
    """Masks known token patterns and any explicitly configured secret values."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        # Longest first so a secret that contains another is fully masked.
        self._secrets = sorted({s for s in secrets if s}, key=len, reverse=True)

    def redact(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, REDACTED)
        for pattern in _TOKEN_PATTERNS:
            text = pattern.sub(REDACTED, text)
        return text


class SecretRedactingFilter(logging.Filter):
    """Redacts secrets from a record's message and exception text before formatting."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self.redactor = SecretRedactor(secrets)

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self.redactor.redact(record.getMessage())
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = self.redactor.redact(record.exc_text)
        return True


class JsonFormatter(logging.Formatter):
    """Formats records as one JSON object per line."""

    def __init__(self, redactor: SecretRedactor | None = None) -> None:
        super().__init__()
        self._redactor = redactor or SecretRedactor()

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info and not record.exc_text:
            record.exc_text = self.formatException(record.exc_info)
        if record.exc_text:
            payload["exception"] = record.exc_text
        for key, value in record.__dict__.items():
            if key not in _STANDARD_RECORD_ATTRS and key not in payload:
                payload[key] = value
        # Redact the final line so extras and exceptions are covered too.
        return self._redactor.redact(json.dumps(payload, default=str))


def _collect_secrets(settings: Settings) -> list[str]:
    candidates = (
        settings.github_token,
        settings.anthropic_api_key,
        settings.openai_api_key,
        settings.gemini_api_key,
        settings.github_oauth_client_secret,
        settings.token_encryption_key,
    )
    return [secret.get_secret_value() for secret in candidates if secret is not None]


def configure_logging(settings: Settings | None = None) -> None:
    """Install a redacting JSON handler on the root logger (safe to call repeatedly)."""
    settings = settings or Settings()
    secrets = _collect_secrets(settings)
    root = logging.getLogger()
    for existing in list(root.handlers):
        if getattr(existing, _HANDLER_MARKER, False):
            root.removeHandler(existing)

    handler = logging.StreamHandler()
    setattr(handler, _HANDLER_MARKER, True)
    redacting_filter = SecretRedactingFilter(secrets)
    handler.addFilter(redacting_filter)
    handler.setFormatter(JsonFormatter(redacting_filter.redactor))
    root.addHandler(handler)
    root.setLevel(settings.log_level)
