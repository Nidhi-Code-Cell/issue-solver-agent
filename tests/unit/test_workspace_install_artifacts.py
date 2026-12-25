"""``WorkspaceManager.hide_install_artifacts``: keep a dependency install out of git (TASK-017).

Real git, local repositories only. The install itself is simulated by writing files.
"""

import subprocess
from pathlib import Path

import pytest

from issue_solver.core.exceptions import PatchApplicationError
from issue_solver.github.workspace import WorkspaceManager, _exclude_pattern
from node_support import REPO_URL, RUN_ID, git, local_workspace, make_origin

ORIGIN_FILES = {
    "app.py": b"print('hi')\n",
    "package.json": b'{"name": "demo"}\n',
    "src/lib.js": b"exports.x = 1\n",
}


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    return make_origin(tmp_path / "origin", ORIGIN_FILES)


@pytest.fixture
def manager(tmp_path: Path, origin: Path) -> WorkspaceManager:
    workspace, _ = local_workspace(tmp_path / "ws", origin)
    workspace.clone_repo(REPO_URL, RUN_ID)
    return workspace


def _clone(manager: WorkspaceManager) -> Path:
    return manager.repo_path


def _simulate_install(clone: Path) -> None:
    (clone / "node_modules" / "dep").mkdir(parents=True)
    (clone / "node_modules" / "dep" / "index.js").write_text("module.exports = 1\n")
    (clone / ".deps").mkdir()
    (clone / ".deps" / "mod.py").write_text("X = 1\n")
    (clone / "package-lock.json").write_text("{}\n")


def test_everything_the_install_created_is_hidden_and_reported(manager: WorkspaceManager) -> None:
    _simulate_install(_clone(manager))

    hidden = manager.hide_install_artifacts()

    assert sorted(hidden) == [".deps/", "node_modules/", "package-lock.json"]


def test_hidden_files_stay_out_of_the_diff_the_file_list_and_git_status(
    manager: WorkspaceManager,
) -> None:
    clone = _clone(manager)
    _simulate_install(clone)
    manager.hide_install_artifacts()
    (clone / "app.py").write_text("print('fixed')\n")

    diff = manager.get_diff()

    assert "app.py" in diff and "fixed" in diff
    assert "node_modules" not in diff and ".deps" not in diff and "package-lock" not in diff
    assert manager.list_files() == ["app.py", "package.json", "src/lib.js"]
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=clone, capture_output=True, text=True, check=True
    )
    assert status.stdout.split() == ["M", "app.py"]


def test_changes_the_install_made_to_tracked_files_are_undone(manager: WorkspaceManager) -> None:
    clone = _clone(manager)
    (clone / "package.json").write_text('{"name": "demo", "rewritten": true}\n')
    (clone / "src" / "lib.js").unlink()

    manager.hide_install_artifacts()

    assert (clone / "package.json").read_text() == '{"name": "demo"}\n'
    assert (clone / "src" / "lib.js").exists()
    assert manager.get_diff() == ""


def test_the_installed_dependencies_survive_the_reset_before_every_patch(
    manager: WorkspaceManager,
) -> None:
    clone = _clone(manager)
    _simulate_install(clone)
    manager.hide_install_artifacts()
    (clone / "app.py").write_text("print('attempt 1')\n")
    (clone / "new_file.py").write_text("x = 1\n")

    manager.reset_changes()  # what generate_and_apply_patch does at the start of every attempt

    assert (clone / "node_modules" / "dep" / "index.js").exists()
    assert (clone / ".deps" / "mod.py").exists()
    assert (clone / "app.py").read_text() == "print('hi')\n"
    assert not (clone / "new_file.py").exists()  # ordinary new files are still cleaned


def test_nothing_new_means_nothing_hidden_and_no_exclude_file_written(
    manager: WorkspaceManager,
) -> None:
    clone = _clone(manager)
    exclude = clone / ".git" / "info" / "exclude"
    before = exclude.read_text() if exclude.exists() else ""

    assert manager.hide_install_artifacts() == []

    assert (exclude.read_text() if exclude.exists() else "") == before


def test_running_it_twice_does_not_duplicate_entries(manager: WorkspaceManager) -> None:
    clone = _clone(manager)
    _simulate_install(clone)
    manager.hide_install_artifacts()
    exclude_text = (clone / ".git" / "info" / "exclude").read_text()

    assert manager.hide_install_artifacts() == []

    assert (clone / ".git" / "info" / "exclude").read_text() == exclude_text


def test_existing_exclude_rules_are_kept(manager: WorkspaceManager) -> None:
    clone = _clone(manager)
    exclude = clone / ".git" / "info" / "exclude"
    exclude.write_text("*.log")  # no trailing newline on purpose
    _simulate_install(clone)

    manager.hide_install_artifacts()

    lines = exclude.read_text().splitlines()
    assert lines[0] == "*.log"
    assert "/node_modules/" in lines and "/.deps/" in lines


def test_the_pushed_commit_does_not_contain_the_install(
    tmp_path: Path, manager: WorkspaceManager, origin: Path
) -> None:
    clone = _clone(manager)
    _simulate_install(clone)
    manager.hide_install_artifacts()
    (clone / "app.py").write_text("print('fixed')\n")
    # A branch from this clone must go to somewhere that accepts pushes.
    git(origin, "config", "receive.denyCurrentBranch", "ignore")

    manager.create_branch_and_push("fix/issue-1-abcd1234", "fix: demo")

    listed = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", "fix/issue-1-abcd1234"],
        cwd=origin,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert sorted(listed) == ["app.py", "package.json", "src/lib.js"]


def test_a_square_bracket_name_hides_only_that_exact_file(manager: WorkspaceManager) -> None:
    clone = _clone(manager)
    (clone / "[x]").write_text("1")  # without escaping, "[x]" would be a glob matching "x"
    manager.hide_install_artifacts()

    (clone / "x").write_text("2")  # created after the install: must stay visible

    assert "x" in manager.list_files()
    assert "[x]" not in manager.list_files()


def test_a_name_starting_with_a_hash_or_bang_is_hidden_literally(
    manager: WorkspaceManager,
) -> None:
    clone = _clone(manager)
    (clone / "#notes").write_text("1")
    (clone / "!bang").write_text("1")

    hidden = manager.hide_install_artifacts()

    assert sorted(hidden) == ["!bang", "#notes"]
    assert manager.list_files() == ["app.py", "package.json", "src/lib.js"]


# --- the pattern builder ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("node_modules/", "/node_modules/"),
        ("a/b/", "/a/b/"),
        ("*", "/\\*"),
        ("a?b", "/a\\?b"),
        ("[x]", "/\\[x\\]"),
        ("back\\slash", "/back\\\\slash"),
        ("#hash", "/\\#hash"),
        ("!neg", "/\\!neg"),
        ("trailing ", "/trailing\\ "),
        ("two  ", "/two\\ \\ "),
        ("in side", "/in side"),
    ],
)
def test_exclude_patterns_are_literal_and_anchored(path: str, expected: str) -> None:
    assert _exclude_pattern(path) == expected


@pytest.mark.parametrize("path", ["bad\nname", "bad\rname"])
def test_a_name_with_a_line_break_cannot_be_written_and_is_refused(path: str) -> None:
    with pytest.raises(PatchApplicationError, match="cannot be handled"):
        _exclude_pattern(path)
