"""LangGraph state shared by every node of the issue-solving workflow.

The field list mirrors the ``AgentState`` contract in API_CONTRACTS.md. A test parses that
document and fails if this class and the contract drift apart.
"""

from typing import TypedDict


class AgentState(TypedDict):
    """Everything the graph knows about one run. Nodes return partial updates of this."""

    run_id: str
    repo_url: str
    issue_number: int
    workspace_path: str
    test_command: str
    sandbox_image: str  # "" means the built-in image
    setup_command: str  # "" means no dependency install
    max_retries: int
    retry_count: int

    # Issue context (untrusted text fetched from GitHub)
    issue_title: str
    issue_body: str
    issue_labels: list[str]
    issue_comments: list[str]

    # Analysis & patch
    candidate_files: list[str]
    root_cause: str
    implementation_plan: str
    diff_patch: str

    # Verification
    test_passed: bool
    test_output: str
    failure_analysis: str

    # Approval & PR
    human_approved: bool | None
    human_comment: str | None
    branch_name: str | None
    pr_url: str | None
    error_message: str | None
