import re
import typing
from pathlib import Path

from issue_solver.agent.state import AgentState

CONTRACT = Path(__file__).resolve().parents[2] / "API_CONTRACTS.md"


def _contract_fields() -> dict[str, str]:
    """Parse ``name: type`` lines of the AgentState class in API_CONTRACTS.md."""
    text = CONTRACT.read_text(encoding="utf-8")
    block = re.search(r"class AgentState\(TypedDict\):\n(.*?)\n```", text, re.DOTALL)
    assert block, "AgentState block not found in API_CONTRACTS.md"
    fields: dict[str, str] = {}
    for line in block.group(1).splitlines():
        match = re.match(r"\s+(\w+):\s*(.+?)\s*(?:#.*)?$", line)
        if match:
            fields[match.group(1)] = match.group(2)
    return fields


def _type_name(annotation: object) -> str:
    return (
        annotation.__name__
        if isinstance(annotation, type) and not typing.get_args(annotation)
        else str(annotation).replace("typing.", "").replace("<class '", "").replace("'>", "")
    )


def test_state_has_exactly_the_documented_fields() -> None:
    documented = _contract_fields()

    assert documented, "no fields parsed from the contract"
    assert set(AgentState.__annotations__) == set(documented)


def test_state_field_types_match_the_contract() -> None:
    documented = _contract_fields()
    actual = {name: _type_name(t) for name, t in typing.get_type_hints(AgentState).items()}

    assert {n: re.sub(r"\s+", "", t) for n, t in actual.items()} == {
        n: re.sub(r"\s+", "", t) for n, t in documented.items()
    }


def test_state_is_a_total_typeddict() -> None:
    assert typing.is_typeddict(AgentState)
    assert AgentState.__total__ is True
    assert len(AgentState.__required_keys__) == len(AgentState.__annotations__)


def test_state_can_be_built_and_is_a_plain_dict() -> None:
    state: AgentState = {
        "run_id": "r1",
        "repo_url": "https://github.com/o/r",
        "issue_number": 1,
        "workspace_path": "/w/r1",
        "test_command": "pytest",
        "sandbox_image": "",
        "setup_command": "",
        "max_retries": 3,
        "retry_count": 0,
        "issue_title": "t",
        "issue_body": "b",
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

    assert isinstance(state, dict)
    assert set(state) == set(AgentState.__annotations__)
