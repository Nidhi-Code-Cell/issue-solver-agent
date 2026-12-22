"""Turns raw, untrusted test-runner output into safe, bounded text for the agent and the DB.

The output comes from running arbitrary repository code, so it is treated as hostile:
terminal escape sequences and control characters are removed, secrets are redacted, and the
size is capped before it reaches an LLM prompt, the database or a pull request.
"""

import re
from dataclasses import dataclass

from issue_solver.core.logging import SecretRedactor

MAX_LOG_CHARS = 10_000
MAX_SUMMARY_LINES = 30
MAX_SUMMARY_CHARS = 2_000
MAX_DETAIL_LINES = 10

# CSI sequences (colors, cursor moves) and OSC sequences (window titles, hyperlinks).
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
# Everything below 0x20 except tab and newline, plus DEL.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_FAILURE_LINE = re.compile(r"^(FAILED|ERROR) ")
_DETAIL_LINE = re.compile(r"^E {2,}")
_RESULT_LINE = re.compile(
    r"^=+ .*\b(passed|failed|errors?|no tests ran|skipped|deselected|warnings?)\b.* =+$"
)


@dataclass(frozen=True)
class ParsedOutput:
    """Cleaned, truncated output plus a short failure summary (empty if nothing failed)."""

    output: str
    summary: str


def clean_text(text: str) -> str:
    """Remove terminal escape sequences and control characters; normalize line endings."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _ANSI.sub("", text)
    return _CONTROL.sub("", text)


def truncate_log(text: str, max_chars: int = MAX_LOG_CHARS) -> str:
    """Cap ``text`` at about ``max_chars``, keeping the start and the (more useful) end."""
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    if len(text) <= max_chars:
        return text
    head_chars = max_chars // 4
    tail_chars = max_chars - head_chars
    omitted = len(text) - head_chars - tail_chars
    marker = f"\n\n[... {omitted} characters truncated ...]\n\n"
    return text[:head_chars] + marker + text[-tail_chars:]


def extract_failure_summary(output: str) -> str:
    """Pull the failing tests, key assertion lines and the final result line from pytest output.

    Returns an empty string when the output contains no failures or errors.
    """
    lines = [line.rstrip() for line in output.splitlines()]
    failures = [line for line in lines if _FAILURE_LINE.match(line)]
    details = [line for line in lines if _DETAIL_LINE.match(line)][:MAX_DETAIL_LINES]
    results = [line for line in lines if _RESULT_LINE.match(line)]
    if not failures and not details:
        return ""

    chosen = failures + details + results[-1:]
    summary = "\n".join(chosen[:MAX_SUMMARY_LINES])
    if len(summary) > MAX_SUMMARY_CHARS:
        summary = summary[: MAX_SUMMARY_CHARS - 3] + "..."
    return summary


def parse_test_output(raw: bytes | str, max_chars: int = MAX_LOG_CHARS) -> ParsedOutput:
    """Decode, sanitize, redact, summarize and truncate raw container output."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    text = SecretRedactor().redact(clean_text(text)).strip()
    # Summarize the full text first so a failure near the end is never lost to truncation.
    return ParsedOutput(output=truncate_log(text, max_chars), summary=extract_failure_summary(text))
