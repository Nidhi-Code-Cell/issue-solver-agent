import io
import json
import logging
from collections.abc import Iterator

import pytest

from issue_solver.core.config import Settings
from issue_solver.core.logging import (
    REDACTED,
    JsonFormatter,
    SecretRedactingFilter,
    SecretRedactor,
    configure_logging,
)

GHP = "ghp_abcdEFGH1234567890"
PAT = "github_pat_11ABCDEF_xyz987"
SK = "sk-ant-api03-abc_DEF-123"


@pytest.fixture
def stream_logger() -> Iterator[tuple[logging.Logger, io.StringIO]]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    redacting_filter = SecretRedactingFilter(["my-custom-secret"])
    handler.addFilter(redacting_filter)
    handler.setFormatter(JsonFormatter(redacting_filter.redactor))
    logger = logging.getLogger("test_logging_logger")
    logger.handlers = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    yield logger, stream
    logger.handlers = []


def _last_line(stream: io.StringIO) -> dict[str, object]:
    parsed: dict[str, object] = json.loads(stream.getvalue().strip().splitlines()[-1])
    return parsed


@pytest.mark.parametrize("token", [GHP, PAT, SK])
def test_token_patterns_are_redacted(token: str) -> None:
    assert SecretRedactor().redact(f"token={token} end") == f"token={REDACTED} end"


def test_configured_secret_is_redacted() -> None:
    assert SecretRedactor(["hunter2-value"]).redact("pw hunter2-value!") == f"pw {REDACTED}!"


def test_empty_secret_is_ignored() -> None:
    assert SecretRedactor([""]).redact("plain text") == "plain text"


def test_message_is_redacted_in_json_output(
    stream_logger: tuple[logging.Logger, io.StringIO],
) -> None:
    logger, stream = stream_logger
    logger.info("using %s and my-custom-secret", GHP)

    entry = _last_line(stream)
    assert entry["message"] == f"using {REDACTED} and {REDACTED}"
    assert entry["level"] == "INFO"
    assert GHP not in stream.getvalue()


def test_extra_fields_are_redacted(stream_logger: tuple[logging.Logger, io.StringIO]) -> None:
    logger, stream = stream_logger
    logger.info("call", extra={"api_key": SK, "run_id": "abc"})

    entry = _last_line(stream)
    assert entry["api_key"] == REDACTED
    assert entry["run_id"] == "abc"


def test_exception_traceback_is_redacted(
    stream_logger: tuple[logging.Logger, io.StringIO],
) -> None:
    logger, stream = stream_logger
    try:
        raise RuntimeError(f"failed with {PAT}")
    except RuntimeError:
        logger.exception("boom")

    assert PAT not in stream.getvalue()
    assert REDACTED in str(_last_line(stream)["exception"])


def test_configure_logging_redacts_settings_secrets(
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, github_token="plain-secret-value", log_level="INFO"
    )
    root = logging.getLogger()
    original_handlers, original_level = list(root.handlers), root.level
    try:
        configure_logging(settings)
        configure_logging(settings)  # idempotent: no duplicate handler
        logging.getLogger("app").info("token plain-secret-value used")
        err_lines = capsys.readouterr().err.strip().splitlines()
    finally:
        root.handlers = original_handlers
        root.setLevel(original_level)

    assert len(err_lines) == 1
    assert "plain-secret-value" not in err_lines[0]
    assert REDACTED in err_lines[0]
