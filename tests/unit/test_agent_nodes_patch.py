"""Tests for generate_and_apply_patch (fake LLM, real git workspace and database)."""

from pathlib import Path
from unittest.mock import patch

import pytest
from node_support import (
    FIX_EDIT,
    PAGINATION,
    PLAN,
    RUN_ID,
    build_deps,
    events_of,
    human_text,
    local_workspace,
    make_origin,
    make_state,
    scripted_llm,
)

from issue_solver.agent.nodes import common
from issue_solver.agent.nodes.investigate import explore_repo
from issue_solver.agent.nodes.patch import (
    MAX_EDITABLE_BYTES,
    MAX_PATCH_ATTEMPTS,
    generate_and_apply_patch,
)
from issue_solver.core.exceptions import PatchApplicationError
from issue_solver.db.repository import RunRepository

FIXED = PAGINATION.replace("page_size - 1", "page_size")
GOOD = {"edits": [FIX_EDIT]}


def _ready(  # type: ignore[no-untyped-def]
    tmp_path: Path,
    repository: RunRepository,
    llm,
    files: dict[str, bytes] | None = None,
    candidates: list[str] | None = None,
    **state_overrides,
):
    """A cloned workspace plus a state that has already been through diagnosis."""
    origin = make_origin(tmp_path / "o", files)
    workspace, _ = local_workspace(tmp_path / "ws", origin)
    deps = build_deps(repository, workspace, llm=llm)
    state = make_state(
        root_cause=PLAN["root_cause"],
        implementation_plan=PLAN["implementation_plan"],
        candidate_files=candidates if candidates is not None else ["pagination.py"],
        **state_overrides,
    )
    state.update(explore_repo(state, deps) | {"candidate_files": state["candidate_files"]})  # type: ignore[typeddict-item]
    return deps, state


def _file(tmp_path: Path, name: str = "pagination.py") -> str:
    return (tmp_path / "ws" / RUN_ID / name).read_text()


# --- the happy path -------------------------------------------------------------------------


def test_edits_are_converted_applied_and_the_diff_is_stored(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps, state = _ready(tmp_path, repository, scripted_llm(GOOD))

    update = generate_and_apply_patch(state, deps)

    assert _file(tmp_path) == FIXED
    assert set(update) == {"diff_patch"}
    assert "-    end = start + page_size - 1" in update["diff_patch"]
    assert "+    end = start + page_size" in update["diff_patch"]
    assert repository.get_run(RUN_ID).diff_patch == update["diff_patch"]


def test_events_record_start_and_completion(tmp_path: Path, repository: RunRepository) -> None:
    deps, state = _ready(tmp_path, repository, scripted_llm(GOOD))

    generate_and_apply_patch(state, deps)

    assert events_of(repository, "generate_and_apply_patch") == [
        ("generate_and_apply_patch", "started", "generate_and_apply_patch started"),
        ("generate_and_apply_patch", "completed", "Patch applied to 1 file(s) (attempt 1)"),
    ]


def test_prompt_contains_the_plan_and_the_candidate_file_contents(
    tmp_path: Path, repository: RunRepository
) -> None:
    llm = scripted_llm(GOOD)
    deps, state = _ready(tmp_path, repository, llm)

    generate_and_apply_patch(state, deps)

    prompt = human_text(llm)
    assert "end index subtracts one" in prompt
    assert "remove the - 1" in prompt
    assert 'source="file/pagination.py"' in prompt
    assert "end = start + page_size - 1" in prompt
    assert "previous patch" not in prompt


def test_creating_a_new_file_and_editing_another_in_one_patch(
    tmp_path: Path, repository: RunRepository
) -> None:
    edits = {
        "edits": [
            FIX_EDIT,
            {"path": "tests/test_extra.py", "search": "", "replace": "def test_x():\n    pass\n"},
        ]
    }
    deps, state = _ready(tmp_path, repository, scripted_llm(edits))

    update = generate_and_apply_patch(state, deps)

    assert (tmp_path / "ws" / RUN_ID / "tests" / "test_extra.py").is_file()
    assert update["diff_patch"].count("diff --git") == 2
    assert events_of(repository, "generate_and_apply_patch")[-1][2].startswith(
        "Patch applied to 2 file(s)"
    )


# --- retrying rejected edits ----------------------------------------------------------------


def test_rejected_edits_are_retried_with_the_exact_error_in_the_prompt(
    tmp_path: Path, repository: RunRepository
) -> None:
    wrong = {"edits": [{**FIX_EDIT, "search": "    end = start + WRONG\n"}]}
    llm = scripted_llm(wrong, GOOD)
    deps, state = _ready(tmp_path, repository, llm)

    update = generate_and_apply_patch(state, deps)

    assert _file(tmp_path) == FIXED
    assert "attempt 2" in events_of(repository, "generate_and_apply_patch")[-1][2]
    second = human_text(llm, 1)
    assert "could not be applied" in second
    assert "search text not found" in second
    assert "WRONG" in second
    assert update["diff_patch"]


def test_a_retry_is_visible_in_the_event_log(tmp_path: Path, repository: RunRepository) -> None:
    wrong = {"edits": [{**FIX_EDIT, "search": "nothing like this"}]}
    deps, state = _ready(tmp_path, repository, scripted_llm(wrong, GOOD))

    generate_and_apply_patch(state, deps)

    messages = [m for _, _, m in events_of(repository, "generate_and_apply_patch")]
    assert any(m.startswith("Retrying patch (attempt 2/3)") for m in messages)


def test_malformed_model_output_is_retried_too(tmp_path: Path, repository: RunRepository) -> None:
    llm = scripted_llm({"edits": []}, GOOD)  # violates min_length=1
    deps, state = _ready(tmp_path, repository, llm)

    generate_and_apply_patch(state, deps)

    assert _file(tmp_path) == FIXED
    assert len(llm.calls) == 2


def test_nothing_is_left_half_applied_between_attempts(
    tmp_path: Path, repository: RunRepository
) -> None:
    # Second edit is invalid, so the converter rejects the whole patch before anything is written.
    bad = {"edits": [FIX_EDIT, {**FIX_EDIT, "path": "README.md", "search": "absent"}]}
    deps, state = _ready(tmp_path, repository, scripted_llm(bad, bad, bad))

    update = generate_and_apply_patch(state, deps)

    assert "error_message" in update
    assert _file(tmp_path) == PAGINATION  # the first, valid edit was not left behind


def test_a_failure_after_files_were_written_is_undone_before_the_next_attempt(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps, state = _ready(tmp_path, repository, scripted_llm(GOOD, GOOD))
    workspace = deps.workspace
    real_apply = workspace.apply_unified_diff
    calls: list[int] = []

    def apply_that_fails_midway(diff: str) -> None:
        calls.append(1)
        if len(calls) == 1:
            (workspace.repo_path / "pagination.py").write_text("half written\n")
            (workspace.repo_path / "debris.txt").write_text("debris")
            raise PatchApplicationError("disk error while applying")
        real_apply(diff)

    with patch.object(workspace, "apply_unified_diff", side_effect=apply_that_fails_midway):
        update = generate_and_apply_patch(state, deps)

    assert _file(tmp_path) == FIXED  # the second attempt started from a pristine checkout
    assert not (tmp_path / "ws" / RUN_ID / "debris.txt").exists()
    assert update["diff_patch"].count("diff --git") == 1


def test_gives_up_after_the_bounded_number_of_attempts(
    tmp_path: Path, repository: RunRepository
) -> None:
    wrong = {"edits": [{**FIX_EDIT, "search": "never matches"}]}
    llm = scripted_llm(*[wrong] * MAX_PATCH_ATTEMPTS)
    deps, state = _ready(tmp_path, repository, llm)

    update = generate_and_apply_patch(state, deps)

    assert len(llm.calls) == MAX_PATCH_ATTEMPTS
    assert "No applicable patch after 3 attempts" in update["error_message"]
    run = repository.get_run(RUN_ID)
    assert run.status == "failed"
    assert run.diff_patch is None
    assert _file(tmp_path) == PAGINATION


def test_provider_outages_are_not_treated_as_bad_edits(
    tmp_path: Path, repository: RunRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(common.time, "sleep", lambda _s: None)
    llm = scripted_llm(*[RuntimeError("503 UNAVAILABLE")] * 3)
    deps, state = _ready(tmp_path, repository, llm)

    update = generate_and_apply_patch(state, deps)

    assert "LLM request failed" in update["error_message"]
    assert len(llm.calls) == 3  # the bounded transient retries only, no extra patch attempts


# --- re-entry: retry after failed tests, or re-run after a crash ----------------------------


def test_a_second_round_replaces_the_old_patch_instead_of_stacking_on_it(
    tmp_path: Path, repository: RunRepository
) -> None:
    first = scripted_llm(GOOD)
    deps, state = _ready(tmp_path, repository, first)
    state["diff_patch"] = generate_and_apply_patch(state, deps)["diff_patch"]
    assert _file(tmp_path) == FIXED

    different = {
        "edits": [
            {**FIX_EDIT, "replace": "    end = min(start + page_size, len(items))\n"},
        ]
    }
    second = scripted_llm(different)
    deps2 = build_deps(repository, deps.workspace, llm=second)
    state["failure_analysis"] = "Fails for the last partial page."

    update = generate_and_apply_patch(state, deps2)

    assert "min(start + page_size, len(items))" in _file(tmp_path)
    assert "page_size - 1" not in _file(tmp_path)
    assert update["diff_patch"].count("min(start") == 1  # one clean diff against the original
    assert repository.get_run(RUN_ID).diff_patch == update["diff_patch"]


def test_the_retry_prompt_carries_the_previous_diff_and_the_test_failure_notes(
    tmp_path: Path, repository: RunRepository
) -> None:
    llm = scripted_llm(GOOD)
    deps, state = _ready(tmp_path, repository, llm)
    state["diff_patch"] = "--- a/pagination.py\n+++ b/pagination.py\n@@ -1 +1 @@\n-old\n+new\n"
    state["failure_analysis"] = "last page is still short"

    generate_and_apply_patch(state, deps)

    prompt = human_text(llm)
    assert "previous patch did not pass" in prompt
    assert "+new" in prompt
    assert "last page is still short" in prompt
    assert 'source="file/pagination.py"' in prompt
    assert "page_size - 1" in prompt  # the model sees the original, pristine file


def test_a_crashed_half_applied_patch_is_discarded_on_rerun(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps, state = _ready(tmp_path, repository, scripted_llm(GOOD))
    (tmp_path / "ws" / RUN_ID / "pagination.py").write_text("garbage left by a crash\n")
    (tmp_path / "ws" / RUN_ID / "stray.txt").write_text("stray")

    generate_and_apply_patch(state, deps)

    assert _file(tmp_path) == FIXED
    assert not (tmp_path / "ws" / RUN_ID / "stray.txt").exists()


def test_works_after_a_restart_with_a_fresh_workspace_object(
    tmp_path: Path, repository: RunRepository
) -> None:
    deps, state = _ready(tmp_path, repository, scripted_llm())
    restarted, _ = local_workspace(tmp_path / "ws", make_origin(tmp_path / "o2"))
    fresh = build_deps(repository, restarted, llm=scripted_llm(GOOD))

    generate_and_apply_patch(state, fresh)

    assert _file(tmp_path) == FIXED


# --- which files the model may edit ---------------------------------------------------------


def test_missing_and_unsafe_candidates_are_skipped_not_fatal(
    tmp_path: Path, repository: RunRepository
) -> None:
    llm = scripted_llm(GOOD)
    deps, state = _ready(
        tmp_path,
        repository,
        llm,
        candidates=["ghost.py", "../../etc/passwd", ".git/config", "src", "pagination.py"],
    )

    generate_and_apply_patch(state, deps)

    prompt = human_text(llm)
    assert prompt.count('source="file/') == 1
    assert 'source="file/pagination.py"' in prompt


def test_no_editable_candidate_fails_clearly_without_calling_the_llm(
    tmp_path: Path, repository: RunRepository
) -> None:
    llm = scripted_llm()
    deps, state = _ready(tmp_path, repository, llm, candidates=["ghost.py"])

    update = generate_and_apply_patch(state, deps)

    assert "None of the candidate files can be edited" in update["error_message"]
    assert llm.calls == []


def test_oversized_and_binary_files_are_never_offered_to_the_model(
    tmp_path: Path, repository: RunRepository
) -> None:
    files = {
        "pagination.py": PAGINATION.encode(),
        "big.py": b"x = 1\n" * (MAX_EDITABLE_BYTES // 6 + 100),
        "blob.dat": b"abc\x00def",
        "latin1.txt": b"caf\xe9\n",
    }
    llm = scripted_llm(GOOD)
    deps, state = _ready(
        tmp_path,
        repository,
        llm,
        files=files,
        candidates=["big.py", "blob.dat", "latin1.txt", "pagination.py"],
    )

    generate_and_apply_patch(state, deps)

    prompt = human_text(llm)
    assert prompt.count('source="file/') == 1
    assert "big.py" not in prompt and "blob.dat" not in prompt and "latin1.txt" not in prompt


def test_at_most_eight_files_are_offered(tmp_path: Path, repository: RunRepository) -> None:
    files = {f"m{i}.py": f"v = {i}\n".encode() for i in range(12)} | {
        "pagination.py": PAGINATION.encode()
    }
    names = [f"m{i}.py" for i in range(12)] + ["pagination.py"]
    llm = scripted_llm({"edits": [{"path": "m0.py", "search": "v = 0", "replace": "v = 9"}]})
    deps, state = _ready(tmp_path, repository, llm, files=files, candidates=names)

    generate_and_apply_patch(state, deps)

    assert human_text(llm).count('source="file/') == 8


def test_edits_to_a_candidate_beyond_the_offered_files_are_refused(
    tmp_path: Path, repository: RunRepository
) -> None:
    files = {f"m{i}.py": f"v = {i}\n".encode() for i in range(12)}
    names = [f"m{i}.py" for i in range(12)]
    ninth = {"edits": [{"path": "m8.py", "search": "v = 8", "replace": "v = 99"}]}
    deps, state = _ready(
        tmp_path, repository, scripted_llm(ninth, ninth, ninth), files=files, candidates=names
    )

    update = generate_and_apply_patch(state, deps)

    assert "was not provided" in update["error_message"]
    assert _file(tmp_path, "m8.py") == "v = 8\n"


# --- safety: the model cannot make the node write outside the allowed set ----------------------


def test_edits_to_files_the_model_was_not_shown_are_rejected(
    tmp_path: Path, repository: RunRepository
) -> None:
    sneaky = {"edits": [{"path": "README.md", "search": "# demo", "replace": "# pwned"}]}
    deps, state = _ready(tmp_path, repository, scripted_llm(sneaky, sneaky, sneaky))

    update = generate_and_apply_patch(state, deps)

    assert "was not provided" in update["error_message"]
    assert (tmp_path / "ws" / RUN_ID / "README.md").read_text() == "# demo\n"


@pytest.mark.parametrize(
    "path", ["../outside.py", ".git/config", ".github/workflows/ci.yml", "/etc/passwd"]
)
def test_dangerous_paths_are_rejected_by_the_schema_and_never_written(
    tmp_path: Path, repository: RunRepository, path: str
) -> None:
    evil = {"edits": [{"path": path, "search": "", "replace": "pwn"}]}
    deps, state = _ready(tmp_path, repository, scripted_llm(evil, evil, evil))

    update = generate_and_apply_patch(state, deps)

    assert "error_message" in update
    assert not (tmp_path / "outside.py").exists()
    assert not (tmp_path / "ws" / RUN_ID / ".github").exists()
    assert repository.get_run(RUN_ID).status == "failed"
