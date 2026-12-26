"""Request validation and response shaping for the REST API schemas."""

import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from issue_solver.api.schemas import (
    MAX_ISSUE_NUMBER,
    CreateRunRequest,
    RunCreatedResponse,
    RunDetail,
    RunEventItem,
    RunSummary,
    UtcDatetime,
)
from issue_solver.db.models import RunEvent, SolveRun

REPO = "https://github.com/octocat/hello-world"


def request(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"repo_url": REPO, "issue_number": 42}
    body.update(overrides)
    return body


# --- CreateRunRequest -----------------------------------------------------------------------


def test_defaults_match_the_api_contract() -> None:
    parsed = CreateRunRequest.model_validate(request())

    assert parsed.max_retries == 3
    assert parsed.test_command == "pytest"
    assert parsed.repo_url == REPO


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        (REPO, REPO),
        (REPO + "/", REPO),
        (REPO + ".git", REPO),
        ("  " + REPO + "  ", REPO),  # surrounding whitespace is stripped before validation
    ],
)
def test_repo_url_is_stored_in_its_canonical_form(raw: str, canonical: str) -> None:
    assert CreateRunRequest.model_validate(request(repo_url=raw)).repo_url == canonical


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ssh://git@github.com/octocat/hello-world",
        "git@github.com:octocat/hello-world.git",
        "http://github.com/octocat/hello-world",
        "https://gitlab.com/octocat/hello-world",
        "https://github.com.evil.com/octocat/hello-world",
        "https://user:pw@github.com/octocat/hello-world",
        "https://github.com/octocat",
        "https://github.com/octocat/hello-world/issues/1",
        "https://github.com/octocat/hello-world?x=1",
        "https://github.com/../hello-world",
        "",
        "   ",
        "not a url",
    ],
)
def test_anything_but_a_github_repository_url_is_rejected(url: str) -> None:
    with pytest.raises(ValidationError, match="repository URL|repo_url"):
        CreateRunRequest.model_validate(request(repo_url=url))


@pytest.mark.parametrize("number", [1, 42, MAX_ISSUE_NUMBER])
def test_valid_issue_numbers(number: int) -> None:
    assert CreateRunRequest.model_validate(request(issue_number=number)).issue_number == number


@pytest.mark.parametrize(
    "number", [0, -1, MAX_ISSUE_NUMBER + 1, 1.5, "abc", None, True, [1], {"n": 1}]
)
def test_invalid_issue_numbers_are_rejected(number: Any) -> None:
    # JSON `true` must not become issue 1 (Pydantic's lax mode would read it as 1).
    with pytest.raises(ValidationError):
        CreateRunRequest.model_validate_json(json.dumps(request(issue_number=number)))


@pytest.mark.parametrize("retries", [1, 3, 10])
def test_valid_max_retries(retries: int) -> None:
    assert CreateRunRequest.model_validate(request(max_retries=retries)).max_retries == retries


@pytest.mark.parametrize("retries", [0, -1, 11, 100, "many", "3", 2.5, True, None])
def test_invalid_max_retries_are_rejected(retries: Any) -> None:
    with pytest.raises(ValidationError):
        CreateRunRequest.model_validate(request(max_retries=retries))


@pytest.mark.parametrize(
    "command", ["pytest", "pytest -q", "python -m pytest tests/ -x", "pytest -k 'a and b'"]
)
def test_valid_test_commands(command: str) -> None:
    assert CreateRunRequest.model_validate(request(test_command=command)).test_command == command


@pytest.mark.parametrize(
    "command", ["", "   ", "pytest 'unclosed", "x" * 257, "pytest\x00", "''", '""', None, 5]
)
def test_invalid_test_commands_are_rejected_before_anything_is_stored(command: Any) -> None:
    with pytest.raises(ValidationError):
        CreateRunRequest.model_validate(request(test_command=command))


@pytest.mark.parametrize(
    "extra", [{"max_retry": 3}, {"branch": "main"}, {"github_token": "ghp_x"}, {"status": "done"}]
)
def test_unknown_fields_are_rejected_so_typos_fail_loudly(extra: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        CreateRunRequest.model_validate(request(**extra))


@pytest.mark.parametrize("missing", ["repo_url", "issue_number"])
def test_required_fields(missing: str) -> None:
    body = request()
    del body[missing]
    with pytest.raises(ValidationError, match="Field required"):
        CreateRunRequest.model_validate(body)


# --- timestamps -----------------------------------------------------------------------------


def dump(value: datetime) -> str:
    return str(TypeAdapter(UtcDatetime).dump_python(value, mode="json"))


def test_naive_datetimes_from_sqlite_are_treated_as_utc() -> None:
    assert dump(datetime(2026, 12, 17, 15, 30, 0)) == "2026-12-17T15:30:00Z"


def test_aware_datetimes_are_converted_to_utc() -> None:
    ist = timezone(timedelta(hours=5, minutes=30))

    assert dump(datetime(2026, 12, 17, 21, 0, 0, tzinfo=ist)) == "2026-12-17T15:30:00Z"
    assert dump(datetime(2026, 12, 17, 15, 30, 0, tzinfo=UTC)) == "2026-12-17T15:30:00Z"


def test_naive_and_aware_forms_of_the_same_instant_serialize_identically() -> None:
    assert dump(datetime(2026, 1, 2, 3, 4, 5, 678000)) == dump(
        datetime(2026, 1, 2, 3, 4, 5, 678000, tzinfo=UTC)
    )


# --- responses ------------------------------------------------------------------------------


def make_run(**overrides: Any) -> SolveRun:
    values: dict[str, Any] = {
        "id": "550e8400-e29b-41d4-a716-446655440000",
        "repo_url": REPO,
        "issue_number": 42,
        "issue_title": "Fix pagination",
        "status": "awaiting_approval",
        "root_cause": "off by one",
        "implementation_plan": "1. fix",
        "diff_patch": "--- a\n+++ b\n",
        "test_command": "pytest",
        "test_passed": True,
        "test_output": "12 passed",
        "retry_count": 1,
        "max_retries": 3,
        "branch_name": None,
        "pr_url": None,
        "error_message": None,
        "created_at": datetime(2026, 12, 17, 15, 30, 0),
        "updated_at": datetime(2026, 12, 17, 15, 32, 10),
    }
    values.update(overrides)
    return SolveRun(**values)


def test_run_detail_has_exactly_the_documented_fields() -> None:
    payload = json.loads(RunDetail.from_run(make_run()).model_dump_json())

    assert list(payload) == [
        "run_id", "repo_url", "issue_number", "issue_title", "status", "root_cause",
        "implementation_plan", "diff_patch", "test_passed", "test_output", "sandbox_image",
        "setup_command", "retry_count", "max_retries", "branch_name", "pr_url", "error_message",
        "created_at", "updated_at",
    ]  # fmt: skip
    assert payload["run_id"] == "550e8400-e29b-41d4-a716-446655440000"
    assert payload["created_at"] == "2026-12-17T15:30:00Z"
    assert "test_command" not in payload  # an internal column, not part of the contract


def test_run_summary_has_exactly_the_documented_fields() -> None:
    payload = json.loads(RunSummary.from_run(make_run(pr_url="https://x/pull/9")).model_dump_json())

    assert list(payload) == [
        "run_id", "repo_url", "issue_number", "issue_title", "status", "retry_count",
        "pr_url", "created_at", "updated_at",
    ]  # fmt: skip
    assert payload["issue_title"] == "Fix pagination"
    assert payload["pr_url"] == "https://x/pull/9"
    assert payload["updated_at"] == "2026-12-17T15:32:10Z"


def test_created_response_has_exactly_the_documented_fields() -> None:
    payload = json.loads(RunCreatedResponse.from_run(make_run(status="queued")).model_dump_json())

    assert list(payload) == ["run_id", "status", "repo_url", "issue_number", "created_at"]
    assert payload["status"] == "queued"


def test_nullable_fields_serialize_as_null() -> None:
    payload = json.loads(
        RunDetail.from_run(
            make_run(issue_title=None, root_cause=None, test_passed=None, diff_patch=None)
        ).model_dump_json()
    )

    assert payload["issue_title"] is None
    assert payload["test_passed"] is None
    assert payload["diff_patch"] is None


def test_event_item_has_exactly_the_documented_fields() -> None:
    event = RunEvent(
        id=7,
        run_id="r",
        node_name="fetch_issue",
        event_type="completed",
        message="Fetched issue #42 with 3 comments",
        created_at=datetime(2026, 12, 17, 15, 30, 2),
    )

    payload = json.loads(RunEventItem.from_event(event).model_dump_json())

    assert payload == {
        "id": 7,
        "node_name": "fetch_issue",
        "event_type": "completed",
        "message": "Fetched issue #42 with 3 comments",
        "created_at": "2026-12-17T15:30:02Z",
    }


# --- sandbox_image and setup_command (TASK-017) ----------------------------------------------


def _request(**overrides: Any) -> dict[str, Any]:
    return {"repo_url": REPO, "issue_number": 42, **overrides}


def test_the_new_request_fields_default_to_none() -> None:
    request = CreateRunRequest(**_request())
    assert request.sandbox_image is None
    assert request.setup_command is None


def test_the_new_request_fields_are_accepted_and_trimmed() -> None:
    request = CreateRunRequest(**_request(sandbox_image=" node:20-slim ", setup_command=" npm ci "))
    assert (request.sandbox_image, request.setup_command) == ("node:20-slim", "npm ci")


@pytest.mark.parametrize(
    "image",
    ["UPPER", "a b", "-x", "a;rm", "a" * 201, "", "node:20\nslim", "node/../x:1;"],
)
def test_a_bad_image_name_is_rejected(image: str) -> None:
    with pytest.raises(ValueError):
        CreateRunRequest(**_request(sandbox_image=image))


@pytest.mark.parametrize("image", ["node:20-slim", "maven:3.9-eclipse-temurin-21", "ghcr.io/o/i:1"])
def test_ordinary_image_names_are_accepted(image: str) -> None:
    assert CreateRunRequest(**_request(sandbox_image=image)).sandbox_image == image


@pytest.mark.parametrize("command", ["", "   ", "echo 'x", "a\x00b", "x" * 257])
def test_a_bad_setup_command_is_rejected_with_its_own_field_name(command: str) -> None:
    with pytest.raises(ValueError) as caught:
        CreateRunRequest(**_request(setup_command=command))
    assert "setup_command" in str(caught.value)


def test_a_bad_test_command_still_names_test_command() -> None:
    with pytest.raises(ValueError) as caught:
        CreateRunRequest(**_request(test_command="echo 'x"))
    assert "test_command could not be parsed" in str(caught.value)


@pytest.mark.parametrize("field", ["sandbox_image", "setup_command"])
@pytest.mark.parametrize("value", [123, ["npm", "ci"], True, {"a": 1}])
def test_the_new_fields_must_be_strings(field: str, value: Any) -> None:
    with pytest.raises(ValueError):
        CreateRunRequest(**_request(**{field: value}))


def test_the_detail_shows_what_the_run_was_asked_to_use() -> None:
    detail = json.loads(
        RunDetail.from_run(
            make_run(sandbox_image="node:20-slim", setup_command="npm ci")
        ).model_dump_json()
    )
    assert (detail["sandbox_image"], detail["setup_command"]) == ("node:20-slim", "npm ci")
