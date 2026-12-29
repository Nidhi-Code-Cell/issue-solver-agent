# System Architecture

## 1. Architectural Principles

- **Modular Separation of Concerns:** API transport, agent orchestration, GitHub integration, Docker sandboxing, and database persistence live in distinct packages under `src/issue_solver/`.
- **Stateful & Resumable:** Long-running agent workflows and human approval pauses are backed by LangGraph checkpointers so runs survive server restarts.
- **Defense in Depth:** Untrusted target repository code is never executed on the host; all test runs happen inside ephemeral, non-root, read-only, network-disabled Docker containers.
- **Human-in-the-Loop by Construction:** The graph cannot reach PR creation without passing through a LangGraph `interrupt()` gate.

---

## 2. High-Level Component Diagram

```text
+-------------------+       HTTP/JSON        +------------------------+
|   User / Client   | ---------------------> |     FastAPI Service    |
|  (Swagger / CLI)  | <--------------------- |  src/issue_solver/api/ |
+-------------------+                        +-----------+------------+
                                                         |
                                                         v
+-------------------+                        +------------------------+
|    GitHub API     | <--------------------> |    LangGraph Engine    |
|  (Issues & PRs)   |                        | src/issue_solver/agent/|
+-------------------+                        +-----+------------+-----+
                                                   |            |
                                    +--------------+            +--------------+
                                    v                                          v
                        +-----------------------+                  +-----------------------+
                        |  Docker Sandbox Runner|                  |   Persistence Layer   |
                        |src/issue_solver/sandbox|                 | src/issue_solver/db/  |
                        +-----------------------+                  +-----------------------+
                                    |                                          |
                                    v                                          v
                        +-----------------------+                  +-----------------------+
                        | Ephemeral Test        |                  | SQLite (Dev) /        |
                        | Container (Isolated)  |                  | PostgreSQL (Prod)     |
                        +-----------------------+                  +-----------------------+
```

---

## 3. Package & Module Responsibilities

| Package | Path | Responsibility |
| :--- | :--- | :--- |
| **API** | `src/issue_solver/api/` | FastAPI app factory, v1 REST routes, Pydantic request/response schemas, dependency injection. |
| **Agent** | `src/issue_solver/agent/` | LangGraph `StateGraph` definition, typed `AgentState`, node implementations, prompt templates, LLM wrapper. |
| **GitHub** | `src/issue_solver/github/` | GitHub REST client (fetch issue, comments, labels; create branch, commit, push, open PR) and local git workspace manager. |
| **Sandbox** | `src/issue_solver/sandbox/` | `docker-py` container lifecycle manager, security hardening flags, timeout enforcement, test output parser. |
| **Database** | `src/issue_solver/db/` | SQLAlchemy 2.0 models (`solve_runs`, `run_events`, `human_approvals`), repositories, and LangGraph checkpointer factory. |
| **Core** | `src/issue_solver/core/` | `pydantic-settings` configuration, structured logging, custom domain exceptions. |

---

### Sign-in (optional)

`AUTH_MODE=local` (default) is single-user with no login. `AUTH_MODE=github` adds GitHub OAuth: the routes in
`api/routes/auth.py`, the OAuth client in `github/oauth.py`, users and sessions in `db/auth_repository.py`, and
token encryption in `core/crypto.py`. Every run belongs to a user (`solve_runs.user_id`), every run endpoint is
scoped to the caller, and the run's graph is built with *that user's* GitHub token (`build_node_deps`). See
`SECURITY.md` section 2a.

### Limits, allowlist and audit (`AUTH_MODE=github`)

Three small parts keep a shared server usable and accountable; none of them applies in `local` mode.

- `core/allowlist.py` parses `ALLOWED_GITHUB_USERS`. It is asked at sign-in and again inside `get_principal`, so a
  name removed from the list stops working at once, not when the session ends.
- `api/limits.py` holds a `SlidingWindowLimiter` per kind of request (reads, writes, sign-in per address) in a
  `Limits` object on `app.state`, and `check_run_quota`. The quota check and the run's creation happen inside one
  lock (`Limits.admission`), so requests that arrive together cannot both take the last place. Counters are in
  memory: one API process is assumed.
- `db/audit_repository.py` appends to `audit_log`. It never raises: a failed write is logged and the action goes on.

Two ASGI middlewares in `api/middleware.py` wrap every request, whatever the mode: `RequestSizeLimitMiddleware`
(`413`) and `SecurityHeadersMiddleware`. At start the API also marks runs that were `queued` or `running` as
failed (`RunRepository.fail_orphaned_runs`): runs execute on this process's threads, so after a start none can
still be working, and left alone they would hold quota places for ever.

### Web UI (`web/`)

A single-page app (React + Vite + TypeScript + Tailwind) outside the Python package. It only uses the
public API (`API_CONTRACTS.md`), runs on its own origin, and is allowed through CORS by the
`CORS_ALLOWED_ORIGINS` setting. It holds no secrets and no business logic: the API decides what is valid,
and the UI repeats the cheap checks only to point at the field early. It polls (every 4 s while a run is
working, 15 s otherwise, nothing while the tab is hidden) instead of keeping a socket open.

On start it asks `GET /auth/me` once. `local` mode means no login and nothing extra on screen; `github` mode
shows either the login screen (a plain link to `/auth/login`, because the API answers with a redirect to
GitHub) or the app with a user menu. Any `401` from a run call asks `/auth/me` again, so a session that ends
while a page is open returns to the login screen instead of leaving error banners. The client sends the
session cookie (`credentials: "include"`); the API therefore names the allowed origins and never uses `*`.

### Deployment (`docker-compose.yml`)

```text
 browser --> web  (nginx, static build, :5173)        browser --> api (uvicorn, :8000) --> db (PostgreSQL)
                                                                         |
                                                                         +--> Docker socket --> test containers
```

`docker compose up --build` starts four services. `db` is PostgreSQL and is not published. `sandbox-image`
builds `issue-solver-sandbox:latest` once and exits. `api` waits for a healthy `db`, applies
`alembic upgrade head`, then runs uvicorn. `web` serves the build. Ports are published on `127.0.0.1` only.
The API starts test containers through the host's Docker daemon, which resolves a bind-mount source on the
*host*; `SANDBOX_HOST_WORKSPACE_ROOT` tells the runner where `WORKSPACE_ROOT` really is. See `DEPLOYMENT.md`
and the Docker socket paragraph in `SECURITY.md`.

## 4. LangGraph Workflow State Machine

```text
[START]
   |
   v
fetch_issue  --->  explore_repo  --->  diagnose_and_plan  --->  generate_and_apply_patch
                                                                           |
                                                                           v
                                                                 run_tests_in_sandbox
                                                                           |
                                              +----------------------------+----------------------------+
                                              | (passed)                   | (failed & retries left)    | (failed & max retries)
                                              v                            v                            v
                                    await_human_approval          analyze_test_failure               mark_failed ---> [END]
                                              |                            |
                                              | (interrupt / resume)       +--> generate_and_apply_patch
                              +---------------+---------------+
                              | (approved)                    | (rejected)
                              v                               v
                          create_pr                      mark_rejected ---> [END]
                              |
                              v
                            [END]
```

### Key Node Contracts
1. **`fetch_issue`**: Calls GitHub API; populates `issue_title`, `issue_body`, `issue_labels`, `issue_comments`.
2. **`explore_repo`**: Clones target repo into `/tmp/workspaces/{run_id}` (configurable); builds file tree and locates candidate files.
3. **`diagnose_and_plan`**: Produces `root_cause` and structured `implementation_plan`.
   3b. **`setup_sandbox`** (only when the run has a `setup_command`): installs the repository's
   dependencies once, in a separate network-enabled container, then hides what it created from git
   (see `SECURITY.md` section 1a). Retries do not repeat it.
4. **`generate_and_apply_patch`**: Generates edits and applies them to the local workspace; stores `diff_patch`.
5. **`run_tests_in_sandbox`**: Mounts workspace into hardened Docker container, runs test command, captures exit code and truncated logs.
6. **`analyze_test_failure`**: Parses traceback/assertion errors and increments `retry_count` before looping back to patch generation.
7. **`await_human_approval`**: Calls `langgraph.types.interrupt(...)` with plan, diff, and test summary. Resumes only via `Command(resume={"approved": bool, "comment": str})`.
8. **`create_pr`**: Creates branch `fix/issue-{number}-{run_id[:8]}`, commits, pushes, and opens a PR. **Never merges.**

---

## 5. Execution & Concurrency Model

- **Background Execution:** `POST /api/v1/runs` validates the request, creates a `solve_runs` record (`status="queued"`), and schedules the LangGraph invocation as a FastAPI background task (or worker coroutine) so HTTP requests return immediately with `202 Accepted`.
- **State Synchronization:** Each node updates both LangGraph's checkpoint state and the `solve_runs` / `run_events` tables so `GET /api/v1/runs/{run_id}` always reflects current progress without reading internal checkpoint blobs.
