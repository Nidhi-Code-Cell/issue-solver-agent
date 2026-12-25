"""The complete issue-solving workflow as a LangGraph ``StateGraph``.

Flow (ARCHITECTURE.md section 4)::

    fetch_issue -> explore_repo -> diagnose_and_plan -> [setup_sandbox] -> generate_and_apply_patch
                                                              |        ^
                                                              v        | (retry_count + 1)
                                                     run_tests_in_sandbox -> analyze_test_failure
                                                       |            |
                                         (tests passed)|            |(retries used up)
                                                       v            v
                                          await_human_approval   mark_failed -> END
                                             |            |
                                    (approved)|            |(rejected)
                                              v            v
                                          create_pr    mark_rejected -> END
                                              |
                                             END

``setup_sandbox`` (install the repository's dependencies, once) only runs when the run has a
``setup_command``; otherwise ``diagnose_and_plan`` goes straight to patching.

Any step that fails returns ``error_message`` and the graph goes straight to ``mark_failed``.
A run's checkpoints are keyed by ``thread_id = run_id`` (see ``thread_config``).
"""

from collections.abc import Callable
from functools import partial
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from issue_solver.agent.nodes.approval import (
    await_human_approval,
    create_pr,
    mark_rejected,
    route_after_approval,
)
from issue_solver.agent.nodes.common import NodeDeps
from issue_solver.agent.nodes.investigate import diagnose_and_plan, explore_repo, fetch_issue
from issue_solver.agent.nodes.patch import generate_and_apply_patch
from issue_solver.agent.nodes.setup import setup_sandbox
from issue_solver.agent.nodes.verify import (
    analyze_test_failure,
    mark_failed,
    route_after_tests,
    run_tests_in_sandbox,
)
from issue_solver.agent.state import AgentState

# LangGraph stops a run after this many steps. Its default of 25 is too small: a run with
# max_retries=10 needs about 36 (6 to reach the first test run, then 3 per retry).
GRAPH_RECURSION_LIMIT = 100

_FAIL = "mark_failed"


def initial_state(
    *,
    run_id: str,
    repo_url: str,
    issue_number: int,
    test_command: str = "pytest",
    max_retries: int = 3,
    sandbox_image: str = "",
    setup_command: str = "",
) -> AgentState:
    """The state a run starts with. Everything else is filled in by the nodes."""
    return {
        "run_id": run_id,
        "repo_url": repo_url,
        "issue_number": issue_number,
        "workspace_path": "",
        "test_command": test_command,
        "sandbox_image": sandbox_image,
        "setup_command": setup_command,
        "max_retries": max_retries,
        "retry_count": 0,
        "issue_title": "",
        "issue_body": "",
        "issue_labels": [],
        "issue_comments": [],
        "candidate_files": [],
        "root_cause": "",
        "implementation_plan": "",
        "diff_patch": "",
        "test_passed": False,
        "test_output": "",
        "failure_analysis": "",
        "human_approved": None,
        "human_comment": None,
        "branch_name": None,
        "pr_url": None,
        "error_message": None,
    }


def thread_config(run_id: str) -> RunnableConfig:
    """The config for every ``invoke``/``get_state`` call of one run (resume uses the same)."""
    return {"configurable": {"thread_id": run_id}, "recursion_limit": GRAPH_RECURSION_LIMIT}


def _continue_unless_failed(next_node: str) -> Callable[[AgentState], str]:
    """Edge that stops a failed run from feeding a broken state into the next step."""

    def route(state: AgentState) -> str:
        return _FAIL if state["error_message"] else next_node

    return route


def _route_after_diagnosis(state: AgentState) -> str:
    """Install dependencies first when the run asked for it, otherwise go straight to patching."""
    if state["error_message"]:
        return _FAIL
    return "setup_sandbox" if state["setup_command"] else "generate_and_apply_patch"


def build_graph(
    deps: NodeDeps, checkpointer: BaseCheckpointSaver[str]
) -> CompiledStateGraph[AgentState, None, AgentState, AgentState]:
    """Wire every node with its dependencies and compile with ``checkpointer``.

    The checkpointer is required: ``interrupt()`` cannot pause without one.
    """
    graph = StateGraph(AgentState)
    nodes: dict[str, Callable[..., Any]] = {
        "fetch_issue": fetch_issue,
        "explore_repo": explore_repo,
        "diagnose_and_plan": diagnose_and_plan,
        "setup_sandbox": setup_sandbox,
        "generate_and_apply_patch": generate_and_apply_patch,
        "run_tests_in_sandbox": run_tests_in_sandbox,
        "analyze_test_failure": analyze_test_failure,
        "await_human_approval": await_human_approval,
        "create_pr": create_pr,
        "mark_failed": mark_failed,
        "mark_rejected": mark_rejected,
    }
    for name, node in nodes.items():
        graph.add_node(name, partial(node, deps=deps))

    graph.add_edge(START, "fetch_issue")
    for source, target in (
        ("fetch_issue", "explore_repo"),
        ("explore_repo", "diagnose_and_plan"),
        ("setup_sandbox", "generate_and_apply_patch"),
        ("generate_and_apply_patch", "run_tests_in_sandbox"),
        ("analyze_test_failure", "generate_and_apply_patch"),
    ):
        graph.add_conditional_edges(
            source, _continue_unless_failed(target), {target: target, _FAIL: _FAIL}
        )

    graph.add_conditional_edges(
        "diagnose_and_plan",
        _route_after_diagnosis,
        {
            "setup_sandbox": "setup_sandbox",
            "generate_and_apply_patch": "generate_and_apply_patch",
            _FAIL: _FAIL,
        },
    )
    graph.add_conditional_edges(
        "run_tests_in_sandbox",
        route_after_tests,
        {
            "await_human_approval": "await_human_approval",
            "analyze_test_failure": "analyze_test_failure",
            _FAIL: _FAIL,
        },
    )
    graph.add_conditional_edges(
        "await_human_approval",
        route_after_approval,
        {"create_pr": "create_pr", "mark_rejected": "mark_rejected", _FAIL: _FAIL},
    )
    graph.add_edge("create_pr", END)
    graph.add_edge("mark_rejected", END)
    graph.add_edge(_FAIL, END)
    return graph.compile(checkpointer=checkpointer)
