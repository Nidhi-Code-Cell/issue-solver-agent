# API Contracts & Agent Interfaces

Base URL: `/api/v1` (plus `/health` at root).

---

## 1. REST API Endpoints

### `GET /health`
Liveness and readiness check.
- **Response `200 OK`:**
  ```json
  {
    "status": "ok",
    "version": "0.1.0",
    "database": "connected",
    "docker": "available"
  }
  ```

---

### `POST /api/v1/runs`
Submit a new GitHub issue to solve.
- **Request Body:**
  ```json
  {
    "repo_url": "https://github.com/owner/repo",
    "issue_number": 42,
    "max_retries": 3,
    "test_command": "pytest"
  }
  ```
  - `max_retries` (optional, default `3`, range `1..10`)
  - `test_command` (optional, default `"pytest"`)
- **Response `202 Accepted`:**
  ```json
  {
    "run_id": "550e8400-e29b-41d4-a716-446655440000",
    "status": "queued",
    "repo_url": "https://github.com/owner/repo",
    "issue_number": 42,
    "created_at": "2026-12-17T15:30:00Z"
  }
  ```
- **Error Responses:** `422 Unprocessable Entity` (invalid GitHub URL or non-positive issue number).

---

### `GET /api/v1/runs`
List solve runs with optional status filter and pagination.
- **Query Params:** `status` (optional), `limit` (default `20`, max `100`), `offset` (default `0`).
- **Response `200 OK`:**
  ```json
  {
    "items": [
      {
        "run_id": "550e8400-e29b-41d4-a716-446655440000",
        "repo_url": "https://github.com/owner/repo",
        "issue_number": 42,
        "status": "awaiting_approval",
        "retry_count": 1,
        "pr_url": null,
        "created_at": "2026-12-17T15:30:00Z",
        "updated_at": "2026-12-17T15:32:10Z"
      }
    ],
    "total": 1
  }
  ```

---

### `GET /api/v1/runs/{run_id}`
Retrieve full details of a solve run, including diagnosis, plan, diff, and test output.
- **Response `200 OK`:**
  ```json
  {
    "run_id": "550e8400-e29b-41d4-a716-446655440000",
    "repo_url": "https://github.com/owner/repo",
    "issue_number": 42,
    "issue_title": "Fix off-by-one error in pagination",
    "status": "awaiting_approval",
    "root_cause": "Slice upper bound excludes last item when page_size == total.",
    "implementation_plan": "1. Update paginate() in src/utils.py...\n2. Add unit test...",
    "diff_patch": "--- a/src/utils.py\n+++ b/src/utils.py\n...",
    "test_passed": true,
    "test_output": "12 passed in 0.42s",
    "retry_count": 0,
    "max_retries": 3,
    "branch_name": null,
    "pr_url": null,
    "error_message": null,
    "created_at": "2026-12-17T15:30:00Z",
    "updated_at": "2026-12-17T15:32:10Z"
  }
  ```
- **Error Responses:** `404 Not Found`.

---

### `GET /api/v1/runs/{run_id}/events`
Retrieve chronological execution events for a run.
- **Response `200 OK`:**
  ```json
  {
    "run_id": "550e8400-e29b-41d4-a716-446655440000",
    "events": [
      {
        "id": 1,
        "node_name": "fetch_issue",
        "event_type": "completed",
        "message": "Fetched issue #42 with 3 comments",
        "created_at": "2026-12-17T15:30:02Z"
      }
    ]
  }
  ```

---

### `POST /api/v1/runs/{run_id}/approve`
Resume a paused run (`status == "awaiting_approval"`) with a human decision.
- **Request Body:**
  ```json
  {
    "approved": true,
    "reviewer": "alice",
    "comment": "Looks clean, please open the PR."
  }
  ```
  - `approved` must be a JSON boolean (`"yes"` or `1` is rejected). `reviewer` is required (1 to 128
    characters). `comment` is optional (up to 2000 characters). Unknown fields are rejected.
- **Response `200 OK`:**
  ```json
  {
    "run_id": "550e8400-e29b-41d4-a716-446655440000",
    "status": "completed",
    "branch_name": "fix/issue-42-550e8400",
    "pr_url": "https://github.com/owner/repo/pull/99",
    "error_message": null
  }
  ```
  - The request waits until the decision has been applied, so `status` is the outcome: `completed`
    (pull request opened), `rejected` (`approved: false`; nothing pushed, no pull request) or `failed`.
  - `error_message` is an addition to the fields above. It is `null` unless `status` is `failed`, in which
    case it explains why (for example the pull request could not be opened). If the branch had already
    been pushed, `branch_name` is set so it can be turned into a pull request by hand.
  - Cancelled by the time the decision is applied: `status` is `cancelled` and nothing is pushed.
- **Error Responses:** `404 Not Found`, `409 Conflict` (the run is not in `awaiting_approval` state, another
  request is already deciding it, or the workflow has not reached the approval step yet; retry shortly),
  `422 Unprocessable Entity` (invalid body; the run keeps waiting).

---

### `POST /api/v1/runs/{run_id}/cancel`
Cancel a `queued` or `running` run and clean up its workspace.
- **Response `200 OK`:** `{"run_id": "...", "status": "cancelled"}`
- **Error Responses:** `404 Not Found`, `409 Conflict` (the run is already `completed`, `rejected`, `failed` or
  `cancelled`, or is `awaiting_approval`: reject it with `approve` and `approved: false` instead).
- **Behavior:** cancellation is cooperative. A step that is already running (an LLM call, a test run)
  finishes, then the run stops before the next step and never reaches the pull request. `cancelled` is final:
  nothing can change the status afterwards. The cloned repository is deleted at once, and again when the
  run stops, in case a running step created it in the meantime.

---

## 2. LangGraph `AgentState` Contract

```python
class AgentState(TypedDict):
    run_id: str
    repo_url: str
    issue_number: int
    workspace_path: str
    test_command: str
    max_retries: int
    retry_count: int

    # Issue context
    issue_title: str
    issue_body: str
    issue_labels: list[str]
    issue_comments: list[str]

    # Analysis & Patch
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
```
