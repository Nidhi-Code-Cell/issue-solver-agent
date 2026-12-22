import pytest

from issue_solver.sandbox.parser import (
    MAX_DETAIL_LINES,
    MAX_SUMMARY_CHARS,
    MAX_SUMMARY_LINES,
    clean_text,
    extract_failure_summary,
    parse_test_output,
    truncate_log,
)

FAILING_RUN = """\
============================= test session starts ==============================
collected 3 items

tests/test_math.py F.F                                                   [100%]

=================================== FAILURES ===================================
_________________________________ test_add _____________________________________

    def test_add():
>       assert add(1, 2) == 4
E       assert 3 == 4
E        +  where 3 = add(1, 2)

tests/test_math.py:5: AssertionError
=========================== short test summary info ============================
FAILED tests/test_math.py::test_add - assert 3 == 4
FAILED tests/test_math.py::test_sub - assert 1 == 2
========================= 2 failed, 1 passed in 0.12s ==========================
"""

PASSING_RUN = """\
============================= test session starts ==============================
collected 12 items

tests/test_math.py ............                                          [100%]

============================== 12 passed in 0.42s ==============================
"""


# --- clean_text -----------------------------------------------------------------------------


def test_ansi_color_codes_are_removed() -> None:
    assert clean_text("\x1b[31mFAILED\x1b[0m test") == "FAILED test"


def test_cursor_and_osc_sequences_are_removed() -> None:
    text = "a\x1b[2J\x1b[1;1Hb\x1b]0;evil title\x07c\x1b]8;;http://x\x1b\\d"

    assert clean_text(text) == "abcd"


def test_control_characters_are_removed_but_tabs_and_newlines_kept() -> None:
    assert clean_text("a\x00b\x07c\x08d\x7fe\tf\ng") == "abcde\tf\ng"


def test_line_endings_are_normalized() -> None:
    assert clean_text("a\r\nb\rc\n") == "a\nb\nc\n"


# --- truncate_log ---------------------------------------------------------------------------


def test_short_text_is_unchanged() -> None:
    assert truncate_log("short", 100) == "short"


def test_long_text_keeps_head_and_tail_and_reports_omitted_count() -> None:
    text = "HEAD" + "x" * 5000 + "TAIL"

    result = truncate_log(text, 1000)

    assert result.startswith("HEAD")
    assert result.endswith("TAIL")
    assert "characters truncated" in result
    assert len(result) < 1100


def test_truncation_marker_count_is_accurate() -> None:
    text = "a" * 5000

    result = truncate_log(text, 1000)

    omitted = int(result.split("[... ")[1].split(" characters")[0])
    kept = len(result) - len(result[result.index("\n\n[...") : result.index("...]") + 6])
    assert omitted + kept == 5000


@pytest.mark.parametrize("limit", [0, -5])
def test_non_positive_limit_is_rejected(limit: int) -> None:
    with pytest.raises(ValueError):
        truncate_log("text", limit)


# --- extract_failure_summary ----------------------------------------------------------------


def test_summary_lists_failures_assertions_and_result_line() -> None:
    summary = extract_failure_summary(FAILING_RUN)

    assert "FAILED tests/test_math.py::test_add - assert 3 == 4" in summary
    assert "FAILED tests/test_math.py::test_sub - assert 1 == 2" in summary
    assert "E       assert 3 == 4" in summary
    assert "2 failed, 1 passed in 0.12s" in summary
    assert "test session starts" not in summary


def test_summary_is_empty_for_a_passing_run() -> None:
    assert extract_failure_summary(PASSING_RUN) == ""


def test_summary_includes_collection_errors() -> None:
    output = "ERROR tests/test_x.py - ImportError: no module named foo\n=== 1 error in 0.1s ===\n"

    summary = extract_failure_summary(output)

    assert "ERROR tests/test_x.py - ImportError" in summary
    assert "1 error in 0.1s" in summary


def test_summary_is_bounded() -> None:
    output = "\n".join(f"FAILED tests/test_{i}.py::t - boom {'x' * 200}" for i in range(500))

    summary = extract_failure_summary(output)

    assert len(summary.splitlines()) <= MAX_SUMMARY_LINES
    assert len(summary) <= MAX_SUMMARY_CHARS


def test_summary_limits_assertion_detail_lines() -> None:
    output = "FAILED t::a - x\n" + "\n".join(f"E   detail {i}" for i in range(100))

    summary = extract_failure_summary(output)

    assert summary.count("E   detail") == MAX_DETAIL_LINES


# --- parse_test_output ----------------------------------------------------------------------


def test_parse_returns_clean_output_and_summary() -> None:
    parsed = parse_test_output(FAILING_RUN.encode())

    assert "2 failed, 1 passed" in parsed.output
    assert "FAILED tests/test_math.py::test_add" in parsed.summary


def test_parse_passing_run_has_no_summary() -> None:
    parsed = parse_test_output(PASSING_RUN)

    assert parsed.summary == ""
    assert "12 passed" in parsed.output


def test_parse_strips_escape_sequences_and_redacts_secrets() -> None:
    raw = "\x1b[31mFAILED\x1b[0m auth with ghp_abcdEFGH1234567890 and sk-ant-secret-key-1"

    parsed = parse_test_output(raw)

    assert "\x1b" not in parsed.output
    assert "ghp_abcdEFGH1234567890" not in parsed.output
    assert "sk-ant-secret-key-1" not in parsed.output
    assert "***REDACTED***" in parsed.output
    assert "ghp_abcdEFGH1234567890" not in parsed.summary


def test_parse_handles_invalid_utf8() -> None:
    parsed = parse_test_output(b"ok \xff\xfe bytes")

    assert parsed.output.startswith("ok ")
    assert "\ufffd" in parsed.output


def test_parse_truncates_but_still_summarizes_failures_at_the_end() -> None:
    raw = "noise\n" * 5000 + "FAILED tests/test_end.py::t - late failure\n"

    parsed = parse_test_output(raw, max_chars=500)

    assert len(parsed.output) < 700
    assert "late failure" in parsed.output
    assert "FAILED tests/test_end.py::t - late failure" in parsed.summary


def test_parse_empty_output() -> None:
    parsed = parse_test_output(b"")

    assert parsed.output == ""
    assert parsed.summary == ""
