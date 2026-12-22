"""Graph nodes 1-3: fetch the issue, explore the repository, diagnose and plan.

Each node is ``node(state, deps) -> partial state update`` (see ``common.py``). Everything the
nodes read from GitHub or the repository is untrusted text: it is only ever passed to the LLM
through the hardened prompt builders and never executed.
"""

import re
from collections.abc import Sequence
from pathlib import PurePosixPath

from issue_solver.agent.nodes.common import NodeDeps, StateUpdate, invoke_structured, run_node
from issue_solver.agent.prompts import DiagnosisPlan, build_diagnosis_messages
from issue_solver.agent.state import AgentState
from issue_solver.core.exceptions import GitHubClientError, LLMOutputError
from issue_solver.core.logging import SecretRedactor
from issue_solver.db.models import RunStatus

MAX_TREE_FILES = 5_000
MAX_HEURISTIC_CANDIDATES = 10
MAX_TITLE_COLUMN_CHARS = 512  # solve_runs.issue_title is String(512)

_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_STOP_WORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "have",
        "has",
        "not",
        "but",
        "are",
        "was",
        "when",
        "what",
        "which",
        "while",
        "into",
        "there",
        "their",
        "been",
        "being",
        "does",
        "did",
        "doing",
        "than",
        "then",
        "also",
        "only",
        "just",
        "very",
        "more",
        "most",
        "some",
        "any",
        "all",
        "can",
        "could",
        "should",
        "would",
        "will",
        "its",
        "bug",
        "issue",
        "error",
        "problem",
        "fix",
        "fixes",
        "please",
        "thanks",
        "expected",
        "actual",
        "instead",
        "every",
        "each",
        "after",
        "before",
        "about",
        "because",
        "using",
        "used",
        "use",
        "test",
        "tests",
    }
)
_IGNORED_DIRS = frozenset(
    {"node_modules", ".venv", "venv", "dist", "build", "vendor", "__pycache__", ".github", ".git"}
)
_IGNORED_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".zip", ".gz", ".lock", ".min.js", ".svg"}
)


def locate_candidate_files(
    file_tree: Sequence[str], issue_text: str, limit: int = MAX_HEURISTIC_CANDIDATES
) -> list[str]:
    """Rank repository files by how strongly the issue text points at them.

    Purely lexical and deterministic: an exact path or filename mentioned in the text scores
    highest, then a file name (without extension) matching a word in the text, then matching
    directory names. It is a hint that orders the file list shown to the LLM, not a decision.
    """
    lowered = issue_text.lower()
    words = {w for w in _WORD.findall(lowered) if w not in _STOP_WORDS}
    prefixes = {w[:5] for w in words if len(w) >= 5}

    scored: list[tuple[int, str]] = []
    for path in file_tree:
        parts = PurePosixPath(path).parts
        if any(p in _IGNORED_DIRS for p in parts[:-1]) or path.lower().endswith(
            tuple(_IGNORED_SUFFIXES)
        ):
            continue
        name = parts[-1].lower()
        stem = name.split(".")[0]
        # "test_pagination" -> {"pagination"}: test and helper files name what they cover.
        pieces = {x for x in re.split(r"[_\-]+", stem) if len(x) >= 3 and x not in _STOP_WORDS}
        score = 0
        if path.lower() in lowered:
            score += 20
        if name in lowered:
            score += 10
        if (
            stem in words
            or pieces & words
            or any(len(x) >= 5 and x[:5] in prefixes for x in pieces)
        ):
            score += 4
        score += min(2, sum(1 for directory in parts[:-1] if directory.lower() in words))
        if score:
            scored.append((score, path))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [path for _, path in scored[:limit]]


def _issue_text(state: AgentState) -> str:
    return "\n".join(
        [
            state["issue_title"],
            state["issue_body"],
            *state["issue_labels"],
            *state["issue_comments"],
        ]
    )


def fetch_issue(state: AgentState, deps: NodeDeps) -> StateUpdate:
    """Node 1: read the issue from GitHub and mark the run as running."""
    run_id = state["run_id"]

    def work() -> tuple[StateUpdate, str]:
        deps.repository.update_run(run_id, status=RunStatus.RUNNING)
        issue = deps.github.fetch_issue(state["repo_url"], state["issue_number"])
        # Issue text may contain pasted credentials. Redact before it reaches the graph state
        # (which is checkpointed to the database) and before any LLM prompt.
        clean = SecretRedactor().redact
        title = clean(issue.title)
        deps.repository.update_run(run_id, issue_title=title[:MAX_TITLE_COLUMN_CHARS])
        update: StateUpdate = {
            "issue_title": title,
            "issue_body": clean(issue.body),
            "issue_labels": [clean(label) for label in issue.labels],
            "issue_comments": [clean(comment) for comment in issue.comments],
        }
        summary = f"Fetched issue #{issue.issue_number} with {len(issue.comments)} comments"
        return update, summary

    return run_node(deps, state, "fetch_issue", work)


def explore_repo(state: AgentState, deps: NodeDeps) -> StateUpdate:
    """Node 2: clone the repository into this run's workspace and shortlist likely files."""
    run_id = state["run_id"]

    def work() -> tuple[StateUpdate, str]:
        deps.workspace.cleanup(run_id)  # a node re-run after a crash must start clean
        path = deps.workspace.clone_repo(state["repo_url"], run_id, token=deps.github_token)
        tree = deps.workspace.list_files(MAX_TREE_FILES)
        if not tree:
            raise GitHubClientError("The repository contains no files")
        candidates = locate_candidate_files(tree, _issue_text(state))
        update: StateUpdate = {"workspace_path": str(path), "candidate_files": candidates}
        return update, f"Cloned repository ({len(tree)} files); {len(candidates)} likely file(s)"

    return run_node(deps, state, "explore_repo", work)


def diagnose_and_plan(state: AgentState, deps: NodeDeps) -> StateUpdate:
    """Node 3: ask the LLM for the root cause and an implementation plan."""
    run_id = state["run_id"]

    def work() -> tuple[StateUpdate, str]:
        deps.workspace.attach(run_id)
        tree = deps.workspace.list_files(MAX_TREE_FILES)
        existing = set(tree)
        hinted = [f for f in state["candidate_files"] if f in existing]
        hinted_set = set(hinted)
        # Likely files first: the prompt only has room for the start of a large file list.
        ordered = hinted + [f for f in tree if f not in hinted_set]

        plan = invoke_structured(
            deps.llm,
            DiagnosisPlan,
            build_diagnosis_messages(
                issue_title=state["issue_title"],
                issue_body=state["issue_body"],
                issue_labels=state["issue_labels"],
                issue_comments=state["issue_comments"],
                file_tree=ordered,
            ),
        )
        # The model may name files that do not exist; keep real ones, else fall back to hints.
        files = [f for f in plan.candidate_files if f in existing] or hinted
        if not files:
            raise LLMOutputError("The diagnosis did not identify any existing file to change")

        deps.repository.update_run(
            run_id, root_cause=plan.root_cause, implementation_plan=plan.implementation_plan
        )
        update: StateUpdate = {
            "root_cause": plan.root_cause,
            "implementation_plan": plan.implementation_plan,
            "candidate_files": files,
        }
        return update, f"Diagnosed root cause; plan covers {len(files)} file(s)"

    return run_node(deps, state, "diagnose_and_plan", work)
