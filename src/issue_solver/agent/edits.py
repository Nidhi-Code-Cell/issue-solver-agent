"""Turns the LLM's text edits into a unified diff, using the real file contents.

LLMs are unreliable at writing diff hunks (wrong line numbers, missing context), so the model
only says *which exact text to replace with what*. This module locates that text in the real
file and writes a correct diff with ``difflib``. The diff then goes through the normal
``WorkspaceManager.apply_unified_diff`` safety checks, unchanged.
"""

import difflib
from collections.abc import Iterable, Mapping

from issue_solver.agent.prompts import FileEdit
from issue_solver.core.exceptions import PatchApplicationError

CONTEXT_LINES = 3
_NO_NEWLINE_MARKER = "\\ No newline at end of file\n"
_SNIPPET_CHARS = 80


def _snippet(text: str) -> str:
    flat = " ".join(text.split())
    return repr(flat if len(flat) <= _SNIPPET_CHARS else flat[:_SNIPPET_CHARS] + "...")


def _locate(path: str, original: str, search: str) -> tuple[int, int]:
    """Return the (start, end) span of the one place ``search`` occurs in ``original``."""
    count = original.count(search)
    if count == 0:
        raise PatchApplicationError(
            f"{path}: search text not found: {_snippet(search)}. Copy it exactly from the "
            "file, including indentation and line breaks."
        )
    if count > 1:
        raise PatchApplicationError(
            f"{path}: search text matches {count} places: {_snippet(search)}. "
            "Include more surrounding lines so it matches exactly one place."
        )
    start = original.index(search)
    return start, start + len(search)


def _apply_edits(path: str, original: str, edits: list[FileEdit]) -> str:
    """Apply several edits to one file. All spans are located in the original text."""
    spans: list[tuple[int, int, str]] = []
    for edit in edits:
        if not edit.search:
            raise PatchApplicationError(
                f"{path}: an edit with empty search text can only create a new file, "
                "but this file already exists"
            )
        start, end = _locate(path, original, edit.search)
        spans.append((start, end, edit.replace))

    spans.sort()
    for (_, previous_end, _), (next_start, _, _) in zip(spans, spans[1:], strict=False):
        if next_start < previous_end:
            raise PatchApplicationError(f"{path}: two edits overlap; merge them into one edit")

    result = original
    for start, end, replacement in reversed(spans):  # back to front keeps earlier offsets valid
        result = result[:start] + replacement + result[end:]
    return result


def _diff_for(path: str, old: str | None, new: str) -> str:
    """Unified diff for one file; ``old`` is None for a new file."""
    old_lines = (old or "").splitlines(keepends=True)
    new_lines = new.splitlines(keepends=True)
    diff = difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile="/dev/null" if old is None else f"a/{path}",
        tofile=f"b/{path}",
        n=CONTEXT_LINES,
    )
    out: list[str] = []
    for line in diff:
        out.append(line)
        # difflib does not mark a missing final newline; git needs the marker to stay valid.
        if line[:1] in " -+" and not line.startswith(("--- ", "+++ ")) and not line.endswith("\n"):
            out.append("\n" + _NO_NEWLINE_MARKER)
    return "".join(out)


def _line_ending(text: str) -> str:
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    if crlf and lf:
        raise PatchApplicationError("file has mixed line endings, which is not supported")
    return "\r\n" if crlf else "\n"


def edits_to_unified_diff(edits: Iterable[FileEdit], file_contents: Mapping[str, str]) -> str:
    """Build one unified diff from ``edits`` against ``file_contents`` (path -> current text).

    Raises ``PatchApplicationError`` with an actionable message when an edit cannot be applied
    exactly: file unknown, search text missing or ambiguous, or overlapping edits. Files whose
    edits change nothing are skipped; it is an error only if no file changes at all.
    """
    by_path: dict[str, list[FileEdit]] = {}
    for edit in edits:
        by_path.setdefault(edit.path, []).append(edit)
    if not by_path:
        raise PatchApplicationError("No edits were provided")

    diffs: list[str] = []
    for path, file_edits in by_path.items():
        creating = [e for e in file_edits if not e.search]
        if path not in file_contents:
            if len(file_edits) != 1 or not creating:
                raise PatchApplicationError(
                    f"{path}: file was not provided; only a new file may be created "
                    "(one edit with empty search text)"
                )
            if not creating[0].replace:
                raise PatchApplicationError(f"{path}: new file contents must not be empty")
            diffs.append(_diff_for(path, None, creating[0].replace))
            continue

        original = file_contents[path]
        ending = _line_ending(original)
        # Match against LF text so the model's "\n" line breaks work for CRLF files too.
        normalized = original.replace("\r\n", "\n")
        normalized_edits = [
            FileEdit.model_construct(
                path=e.path,
                search=e.search.replace("\r\n", "\n"),
                replace=e.replace.replace("\r\n", "\n"),
            )
            for e in file_edits
        ]
        updated = _apply_edits(path, normalized, normalized_edits)
        if updated == normalized:
            continue  # a harmless no-op edit (replace == search); do not fail the patch
        updated = updated.replace("\n", ending) if ending == "\r\n" else updated
        diffs.append(_diff_for(path, original, updated))

    if not diffs:
        raise PatchApplicationError("The edits do not change any file")
    return "".join(diffs)
