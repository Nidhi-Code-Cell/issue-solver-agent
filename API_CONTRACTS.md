# API Contracts & Agent Interfaces

Base URL: `/api/v1` (plus `/health` and `/auth` at root).

**Who may call.** With the default `AUTH_MODE=local` there is no sign-in and every call below is open (keep the
server on `127.0.0.1`). With `AUTH_MODE=github` (see section 1a) every `/api/v1` call needs a signed-in session
cookie and answers `401 {"detail": "Not signed in"}` without one; a run that belongs to someone else answers `404`,
exactly like a run that does not exist; and every `POST` must carry an `Origin` header of the web app or the API
itself, otherwise `403`. `/health` is always public.

**Limits (`AUTH_MODE=github`; see `SECURITY.md` section 2c).** Any `/api/v1` call can answer `429 Too Many
Requests` with a plain `detail` and, where the wait is known, a `Retry-After` header (whole seconds): too many
requests per minute, or, for `POST /api/v1/runs`, a run quota (runs in progress, runs in the last 24 hours, or
the whole server busy). A body larger than `MAX_REQUEST_BYTES` (default 65536) is `413`. A signed-in account that is
no longer on `ALLOWED_GITHUB_USERS` is treated as not signed in (`401`). None of this applies in `local` mode,
except the body limit. Every response carries `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`,
`Content-Security-Policy` and `Cache-Control: no-store` (the documentation pages are the exception).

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
Submit a new GitHub issue to solve. With sign-in, the run belongs to the signed-in user and acts with their
own GitHub token.
- **Request Body:**
  ```json
  {
    "repo_url": "https://github.com/owner/repo",
    "issue_number": 42,
    "max_retries": 3,
    "test_command": "pytest",
    "sandbox_image": "node:20-slim",
    "setup_command": "npm ci"
  }
  ```
  - `max_retries` (optional, default `3`, range `1..10`)
  - `test_command` (optional, default `"pytest"`)
  - `sandbox_image` (optional, default: the built-in Python image). Image to run the tests in.
    Must be the built-in image or listed in the server's `ALLOWED_SANDBOX_IMAGES`, and must already
    exist locally (`docker pull`); it is never pulled automatically. Max 200 characters.
  - `setup_command` (optional, default: none). Installs dependencies **before** the tests, in a
    separate container that has network access. Runs once per run, as an argument list (no shell;
    write `sh -c "a && b"` for a shell). Dependencies must be installed inside the repository
    folder (`npm ci`, `pip install --target .deps ...`); anything the install creates is kept out
    of the diff and the pull request. Disabled unless the server sets `SANDBOX_SETUP_ENABLED=true`.
    The tests themselves never get network access. Python example:
    `"setup_command": "pip install --target .deps -r requirements.txt"` with
    `"test_command": "env PYTHONPATH=.deps pytest"`.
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
- **Error Responses:** `422 Unprocessable Entity` (invalid GitHub URL, non-positive issue number,
  an unparsable command or malformed image name, an image that is not allowed, or a
  `setup_command` while the install phase is disabled; the last two have a plain-text `detail`
  that says what to change).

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
        "issue_title": "Fix off-by-one error in pagination",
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
    "sandbox_image": null,
    "setup_command": null,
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
- **With sign-in:** the `reviewer` field is still required, but the decision is recorded under the **signed-in
  account**, whatever name is sent.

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

## 1a. Sign-in endpoints (`AUTH_MODE=github`)

In `local` mode `/auth/login`, `/auth/callback` and `/auth/logout` answer `404`.

### `GET /auth/login`
Starts signing in. Answers `302` to GitHub's authorization page and sets a short-lived `HttpOnly` cookie
holding a random `state`. Nothing in the request can change where the browser is sent.

### `GET /auth/callback?code=...&state=...`
Where GitHub sends the browser back. Checks `state` against the cookie (a missing or different value ends the
attempt before GitHub is contacted), trades `code` for the user's token, stores it encrypted, starts a session and
answers `302` to `WEB_APP_URL` with the session cookie (`HttpOnly`, `SameSite=Lax`, and `Secure` plus the
`__Host-` name prefix over https). A failure also answers `302` to `WEB_APP_URL`, with
`?login_error=` one of `invalid_state`, `access_denied`, `github_error` or `not_allowed` (the account is not on
`ALLOWED_GITHUB_USERS`: nothing is stored for it), and no session. A `code` or `state`
longer than 300 characters is `422`.

### `GET /auth/me`
Always `200`, never cached.
```json
{ "mode": "github", "authenticated": true,
  "user": { "login": "octocat", "name": "The Octocat", "avatar_url": "https://avatars.githubusercontent.com/u/1" } }
```
Not signed in: `"authenticated": false, "user": null`. In `local` mode: `{"mode": "local", "authenticated": true,
"user": null}`. No token is ever returned.

### `POST /auth/logout`
Deletes this browser's session on the server and clears the cookie. Always `200 {"signed_out": true}`, also when
nobody was signed in. Needs the web app's `Origin`.

---

## 1b. Audit log

### `GET /api/v1/audit?limit=50&offset=0`
Your own entries in the audit log, newest first (`limit` 1 to 100). With sign-in only entries you made are
returned, never anyone else's; in `local` mode there is one operator, so every entry is theirs.
```json
{ "items": [
    { "id": 12, "at": "2026-12-29T10:15:00Z", "action": "run.approved", "actor": "octocat",
      "run_id": "6f1c...", "detail": "reviewer=octocat; result=completed; pr=https://github.com/o/r/pull/9" } ],
  "total": 12 }
```
`action` is one of `auth.signed_in`, `auth.sign_in_refused`, `auth.signed_out`, `run.created`, `run.approved`,
`run.rejected`, `run.cancelled`. `detail` is one line with secrets removed and is at most 1000 characters.
Refused sign-ins have no account, so they are visible only to the operator in the database.

---

## 2. LangGraph `AgentState` Contract

```python
class AgentState(TypedDict):
    run_id: str
    repo_url: str
    issue_number: int
    workspace_path: str
    test_command: str
    sandbox_image: str
    setup_command: str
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
