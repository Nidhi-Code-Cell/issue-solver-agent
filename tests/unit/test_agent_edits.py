"""Tests for edits_to_unified_diff; generated diffs are applied with the real WorkspaceManager."""

import os
import subprocess
from pathlib import Path

import pytest

from issue_solver.agent.edits import edits_to_unified_diff
from issue_solver.agent.prompts import FileEdit
from issue_solver.core.exceptions import PatchApplicationError
from issue_solver.github.workspace import WorkspaceManager

RUN_ID = "run-1"

PAGINATION = (
    "def paginate(items, page, page_size):\n"
    '    """Return the items on a 1-based page."""\n'
    "    start = (page - 1) * page_size\n"
    "    end = start + page_size - 1\n"
    "    return items[start:end]\n"
)


def edit(path: str, search: str, replace: str) -> FileEdit:
    return FileEdit(path=path, search=search, replace=replace)


def _git(cwd: Path, *args: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env)


def make_workspace(tmp_path: Path, files: dict[str, bytes]) -> WorkspaceManager:
    repo = tmp_path / RUN_ID
    for rel, data in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "core.autocrlf", "false")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    manager = WorkspaceManager(tmp_path)
    manager.attach(RUN_ID)
    return manager


def contents_of(manager: WorkspaceManager, paths: list[str]) -> dict[str, str]:
    return {p: (manager.repo_path / p).read_bytes().decode() for p in paths}


def apply_edits(
    manager: WorkspaceManager, edits: list[FileEdit], paths: list[str]
) -> dict[str, bytes]:
    """Convert, apply with WorkspaceManager, and return the resulting files as bytes."""
    diff = edits_to_unified_diff(edits, contents_of(manager, paths))
    manager.apply_unified_diff(diff)
    return {p: (manager.repo_path / p).read_bytes() for p in paths}


# --- the case Gemini failed on ---------------------------------------------------------------


def test_the_off_by_one_fix_that_gemini_got_right_but_could_not_format(tmp_path: Path) -> None:
    manager = make_workspace(tmp_path, {"pagination.py": PAGINATION.encode()})

    result = apply_edits(
        manager,
        [
            edit(
                "pagination.py",
                "    end = start + page_size - 1\n",
                "    end = start + page_size\n",
            )
        ],
        ["pagination.py"],
    )

    assert result["pagination.py"].decode() == PAGINATION.replace("page_size - 1", "page_size")


def test_diff_has_correct_line_numbers_and_context() -> None:
    diff = edits_to_unified_diff(
        [edit("pagination.py", "    end = start + page_size - 1", "    end = start + page_size")],
        {"pagination.py": PAGINATION},
    )

    assert diff.startswith("--- a/pagination.py\n+++ b/pagination.py\n@@ -1,5 +1,5 @@\n")
    assert "-    end = start + page_size - 1\n" in diff
    assert "+    end = start + page_size\n" in diff
    assert " def paginate(items, page, page_size):\n" in diff  # context lines are present


# --- editing existing files ------------------------------------------------------------------


def test_multiple_edits_in_one_file(tmp_path: Path) -> None:
    original = "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\nf = 6\ng = 7\nh = 8\ni = 9\nj = 10\n"
    manager = make_workspace(tmp_path, {"m.py": original.encode()})

    result = apply_edits(
        manager,
        [edit("m.py", "j = 10", "j = 100"), edit("m.py", "a = 1", "a = 11")],  # any order
        ["m.py"],
    )

    assert result["m.py"].decode() == original.replace("j = 10", "j = 100").replace(
        "a = 1", "a = 11"
    )


def test_edits_in_several_files(tmp_path: Path) -> None:
    manager = make_workspace(tmp_path, {"a.py": b"x = 1\n", "pkg/b.py": b"y = 2\n"})

    result = apply_edits(
        manager,
        [edit("a.py", "x = 1", "x = 10"), edit("pkg/b.py", "y = 2", "y = 20")],
        ["a.py", "pkg/b.py"],
    )

    assert result == {"a.py": b"x = 10\n", "pkg/b.py": b"y = 20\n"}


def test_multi_line_search_and_replace(tmp_path: Path) -> None:
    original = "def f(x):\n    if x:\n        return 1\n    return 0\n"
    manager = make_workspace(tmp_path, {"f.py": original.encode()})

    result = apply_edits(
        manager,
        [edit("f.py", "    if x:\n        return 1\n", "    if x > 0:\n        return 2\n")],
        ["f.py"],
    )

    assert result["f.py"].decode() == "def f(x):\n    if x > 0:\n        return 2\n    return 0\n"


def test_deleting_text_with_an_empty_replace(tmp_path: Path) -> None:
    manager = make_workspace(tmp_path, {"f.py": b"a = 1\nDEBUG = True\nb = 2\n"})

    result = apply_edits(manager, [edit("f.py", "DEBUG = True\n", "")], ["f.py"])

    assert result["f.py"] == b"a = 1\nb = 2\n"


def test_tabs_unicode_and_special_characters(tmp_path: Path) -> None:
    original = "def f():\n\treturn 'caf\u00e9 \u2713 {x} $HOME %s'\n"
    manager = make_workspace(tmp_path, {"f.py": original.encode()})

    result = apply_edits(manager, [edit("f.py", "\treturn 'caf\u00e9", "\treturn 'cafe")], ["f.py"])

    assert result["f.py"].decode() == original.replace("caf\u00e9", "cafe")


def test_edits_are_matched_against_the_original_not_earlier_edits(tmp_path: Path) -> None:
    manager = make_workspace(tmp_path, {"f.py": b"x = 1\ny = 2\n"})

    # The second search only exists in the first edit's replacement, so it must not match.
    diff_edits = [edit("f.py", "x = 1", "z = 9"), edit("f.py", "z = 9", "w = 0")]

    with pytest.raises(PatchApplicationError, match="not found"):
        edits_to_unified_diff(diff_edits, contents_of(manager, ["f.py"]))


# --- new files -------------------------------------------------------------------------------


def test_creating_a_new_file(tmp_path: Path) -> None:
    manager = make_workspace(tmp_path, {"app.py": b"x = 1\n"})
    diff = edits_to_unified_diff(
        [edit("tests/test_new.py", "", "def test_x():\n    assert True\n")], {"app.py": "x = 1\n"}
    )

    manager.apply_unified_diff(diff)

    assert diff.startswith("--- /dev/null\n+++ b/tests/test_new.py\n")
    assert (manager.repo_path / "tests" / "test_new.py").read_text() == (
        "def test_x():\n    assert True\n"
    )


def test_new_file_without_trailing_newline_is_valid(tmp_path: Path) -> None:
    manager = make_workspace(tmp_path, {"app.py": b"x = 1\n"})
    diff = edits_to_unified_diff([edit("n.txt", "", "no newline")], {})

    manager.apply_unified_diff(diff)

    assert (manager.repo_path / "n.txt").read_bytes() == b"no newline"
    assert "\\ No newline at end of file" in diff


def test_new_file_may_not_be_empty_or_mixed_with_other_edits() -> None:
    with pytest.raises(PatchApplicationError, match="must not be empty"):
        edits_to_unified_diff([edit("n.py", "", "")], {})
    with pytest.raises(PatchApplicationError, match="was not provided"):
        edits_to_unified_diff([edit("n.py", "", "a"), edit("n.py", "b", "c")], {})


# --- line endings and end-of-file handling ---------------------------------------------------


def test_crlf_file_is_edited_and_stays_crlf(tmp_path: Path) -> None:
    original = b"a = 1\r\nb = 2\r\nc = 3\r\n"
    manager = make_workspace(tmp_path, {"w.py": original})

    result = apply_edits(manager, [edit("w.py", "b = 2\nc = 3\n", "b = 20\nc = 30\n")], ["w.py"])

    assert result["w.py"] == b"a = 1\r\nb = 20\r\nc = 30\r\n"


def test_file_without_trailing_newline_is_edited_safely(tmp_path: Path) -> None:
    manager = make_workspace(tmp_path, {"n.py": b"a = 1\nb = 2"})

    result = apply_edits(manager, [edit("n.py", "b = 2", "b = 3")], ["n.py"])

    assert result["n.py"] == b"a = 1\nb = 3"


def test_adding_a_trailing_newline(tmp_path: Path) -> None:
    manager = make_workspace(tmp_path, {"n.py": b"a = 1"})

    result = apply_edits(manager, [edit("n.py", "a = 1", "a = 1\n")], ["n.py"])

    assert result["n.py"] == b"a = 1\n"


def test_mixed_line_endings_are_refused() -> None:
    with pytest.raises(PatchApplicationError, match="mixed line endings"):
        edits_to_unified_diff([edit("m.py", "a", "b")], {"m.py": "a\r\nb\nc\r\n"})


# --- failures give actionable messages -------------------------------------------------------


def test_search_text_not_found() -> None:
    with pytest.raises(PatchApplicationError) as info:
        edits_to_unified_diff(
            [edit("f.py", "return 99", "return 1")], {"f.py": "def f():\n    return 0\n"}
        )

    assert "f.py: search text not found" in str(info.value)
    assert "'return 99'" in str(info.value)
    assert "indentation" in str(info.value)


def test_search_text_matching_several_places() -> None:
    with pytest.raises(PatchApplicationError) as info:
        edits_to_unified_diff([edit("f.py", "x = 1", "x = 2")], {"f.py": "x = 1\ny = 0\nx = 1\n"})

    assert "matches 2 places" in str(info.value)
    assert "more surrounding lines" in str(info.value)


def test_whitespace_differences_do_not_match() -> None:
    with pytest.raises(PatchApplicationError, match="not found"):
        edits_to_unified_diff([edit("f.py", "x  =  1", "x = 2")], {"f.py": "x = 1\n"})


def test_overlapping_edits_are_refused() -> None:
    with pytest.raises(PatchApplicationError, match="overlap"):
        edits_to_unified_diff(
            [edit("f.py", "abcdef", "X"), edit("f.py", "defghi", "Y")], {"f.py": "abcdefghi\n"}
        )


def test_edits_that_change_nothing_at_all_are_refused() -> None:
    with pytest.raises(PatchApplicationError, match="do not change any file"):
        edits_to_unified_diff([edit("f.py", "x = 1", "x = 1")], {"f.py": "x = 1\n"})


def test_a_no_op_edit_in_another_file_is_skipped_not_fatal(tmp_path: Path) -> None:
    # Seen live with Gemini: the real fix plus a redundant edit that rewrites another
    # file with identical text. The fix must still go through.
    manager = make_workspace(tmp_path, {"a.py": b"x = 1\n", "b.py": b"y = 2\n"})

    result = apply_edits(
        manager,
        [edit("a.py", "x = 1", "x = 10"), edit("b.py", "y = 2", "y = 2")],
        ["a.py", "b.py"],
    )

    assert result == {"a.py": b"x = 10\n", "b.py": b"y = 2\n"}


def test_a_no_op_edit_does_not_hide_a_real_error_in_the_same_file() -> None:
    with pytest.raises(PatchApplicationError, match="not found"):
        edits_to_unified_diff(
            [edit("f.py", "x = 1", "x = 1"), edit("f.py", "missing", "z")],
            {"f.py": "x = 1\n"},
        )


def test_unknown_file_cannot_be_edited() -> None:
    with pytest.raises(PatchApplicationError, match="was not provided"):
        edits_to_unified_diff([edit("secret.py", "a", "b")], {"f.py": "a\n"})


def test_empty_search_on_an_existing_file_is_refused() -> None:
    with pytest.raises(PatchApplicationError, match="already exists"):
        edits_to_unified_diff([edit("f.py", "", "new")], {"f.py": "a\n"})


def test_no_edits_is_refused() -> None:
    with pytest.raises(PatchApplicationError, match="No edits"):
        edits_to_unified_diff([], {})


# --- safety: the generated diff still goes through the workspace checks ----------------------


def test_edit_paths_are_validated_by_the_schema_before_conversion() -> None:
    for bad in (
        "../x.py",
        "/etc/passwd",
        ".git/config",
        ".github/workflows/ci.yml",
        "a b.py",
        "a\nb.py",
        "C:\\x.py",
        "",
    ):
        with pytest.raises(ValueError):
            FileEdit(path=bad, search="a", replace="b")


def test_search_text_cannot_smuggle_a_second_diff_header(tmp_path: Path) -> None:
    # The replacement is plain data inside one hunk line, never parsed as diff structure.
    manager = make_workspace(tmp_path, {"f.py": b"x = 1\n"})
    evil = "x = 2\n--- a/other.py\n+++ b/other.py\n"

    diff = edits_to_unified_diff([edit("f.py", "x = 1", evil)], {"f.py": "x = 1\n"})
    manager.apply_unified_diff(diff)

    # The smuggled header lines are ordinary file text; the original trailing newline remains.
    expected = "x = 2\n--- a/other.py\n+++ b/other.py\n\n"
    assert (manager.repo_path / "f.py").read_text() == expected
    assert not (manager.repo_path / "other.py").exists()


def test_generated_diffs_pass_the_workspace_path_validation(tmp_path: Path) -> None:
    manager = make_workspace(tmp_path, {"f.py": b"x = 1\n"})
    diff = edits_to_unified_diff([edit("f.py", "x = 1", "x = 2")], {"f.py": "x = 1\n"})

    manager.apply_unified_diff(diff)

    assert manager.get_diff().count("diff --git") == 1
