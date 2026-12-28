# Implementation Roadmap (`TASKS.md`)

This document breaks down the **GitHub Issue Solver AI Agent** into small, independently implementable tasks organized into 6 phases. Implement tasks sequentially unless dependencies allow parallel work.

---

## Phase 1: Project Setup & Core Foundation

### `TASK-001`: Configure Python Package, Tooling & Environment Settings
- **Objective:** Set up `pyproject.toml` dependencies, `ruff`/`mypy`/`pytest` configuration, and `pydantic-settings` config loader.
- **What to Implement:**
  - Add runtime and dev dependencies to `pyproject.toml`.
  - Create `src/issue_solver/core/config.py` with `Settings(BaseSettings)` loading `GITHUB_TOKEN`, LLM keys, `DATABASE_URL`, `SANDBOX_IMAGE`, `SANDBOX_TIMEOUT_SECONDS`, `MAX_RETRIES`, and `WORKSPACE_ROOT`.
  - Create `src/issue_solver/core/exceptions.py` with domain exceptions (`GitHubClientError`, `SandboxError`, `PatchApplicationError`, `RunNotFoundError`, `InvalidStateTransitionError`).
- **Expected Files:** `pyproject.toml`, `src/issue_solver/core/config.py`, `src/issue_solver/core/exceptions.py`
- **Dependencies:** None
- **Acceptance Criteria:**
  - `Settings` loads defaults cleanly without requiring optional keys during unit tests.
  - Invalid `SANDBOX_TIMEOUT_SECONDS <= 0` raises a Pydantic `ValidationError`.
- **Tests Required:** `tests/unit/test_config.py` verifying defaults, `.env` overrides, and validation errors.
- **Definition of Done:** `ruff check`, `mypy src`, and `pytest tests/unit/test_config.py` pass.

### `TASK-002`: Structured Logging & Secret Redaction
- **Objective:** Configure structured logging that automatically redacts sensitive tokens (`GITHUB_TOKEN`, API keys).
- **What to Implement:**
  - Create `src/issue_solver/core/logging.py` with a JSON/structured formatter and a `SecretRedactingFilter` that masks `ghp_`, `github_pat_`, `sk-`, and configured secret values.
- **Expected Files:** `src/issue_solver/core/logging.py`
- **Dependencies:** `TASK-001`
- **Acceptance Criteria:**
  - Logged messages containing mock tokens output `***REDACTED***`.
- **Tests Required:** `tests/unit/test_logging.py` asserting tokens are redacted in log output.
- **Definition of Done:** Unit tests pass and `mypy src` reports zero errors.

---

## Phase 2: Database & State Persistence

### `TASK-003`: SQLAlchemy 2.0 Models & Session Factory
- **Objective:** Define the relational schema for `solve_runs`, `run_events`, and `human_approvals`.
- **What to Implement:**
  - Create `src/issue_solver/db/models.py` matching `DATABASE_DESIGN.md`.
  - Create `src/issue_solver/db/session.py` with SQLAlchemy `create_engine`, `SessionLocal`, and `get_db()` dependency.
- **Expected Files:** `src/issue_solver/db/models.py`, `src/issue_solver/db/session.py`
- **Dependencies:** `TASK-001`
- **Acceptance Criteria:**
  - Tables can be created on an isolated SQLite database and queried via SQLAlchemy 2.0 `select()`.
- **Tests Required:** `tests/integration/test_db_models.py` testing CRUD and foreign-key relationships (`solve_runs` -> `run_events`, `human_approvals`).
- **Definition of Done:** Integration tests pass with a temporary SQLite DB.

### `TASK-004`: Alembic Migrations Setup
- **Objective:** Set up Alembic for schema migrations.
- **What to Implement:**
  - Initialize `alembic.ini` and `alembic/env.py` pointing to `Base.metadata` and `Settings.database_url`.
  - Generate the initial migration creating `solve_runs`, `run_events`, and `human_approvals`.
- **Expected Files:** `alembic.ini`, `alembic/env.py`, `alembic/versions/0001_initial.py`
- **Dependencies:** `TASK-003`
- **Acceptance Criteria:**
  - `alembic upgrade head` creates all tables cleanly on a fresh SQLite DB.
- **Tests Required:** `tests/integration/test_migrations.py` running `upgrade head` and `downgrade base`.
- **Definition of Done:** Migration round-trip succeeds in tests.

### `TASK-005`: Run Repository & LangGraph Checkpointer Factory
- **Objective:** Implement repository methods for run state/events and the LangGraph checkpointer factory.
- **What to Implement:**
  - Create `src/issue_solver/db/repository.py` with `RunRepository` (`create_run`, `get_run`, `list_runs`, `update_run`, `add_event`, `record_approval`).
  - Create `src/issue_solver/db/checkpointer.py` returning `SqliteSaver` (for SQLite URLs) or `PostgresSaver` (for PostgreSQL URLs).
- **Expected Files:** `src/issue_solver/db/repository.py`, `src/issue_solver/db/checkpointer.py`
- **Dependencies:** `TASK-003`
- **Acceptance Criteria:**
  - Repository methods persist and retrieve run updates and events atomically.
  - Checkpointer factory returns `SqliteSaver` for `sqlite:///` URLs.
- **Tests Required:** `tests/integration/test_repository.py`
- **Definition of Done:** All repository and checkpointer tests pass.

---

## Phase 3: GitHub Integration & Repo Explorer

### `TASK-006`: GitHub URL Validator & Issue Fetcher
- **Objective:** Validate GitHub repository URLs and fetch issue metadata, labels, and comments.
- **What to Implement:**
  - Create `src/issue_solver/github/schemas.py` (`IssueContext` Pydantic model).
  - Create `src/issue_solver/github/client.py` with `parse_repo_url()` (strictly allowing `https://github.com/<owner>/<repo>`) and `fetch_issue(repo_url, issue_number)`.
- **Expected Files:** `src/issue_solver/github/schemas.py`, `src/issue_solver/github/client.py`
- **Dependencies:** `TASK-001`, `TASK-002`
- **Acceptance Criteria:**
  - Rejects `file://`, `ssh://`, and non-GitHub URLs.
  - Returns `IssueContext` with title, body, labels, and comments.
- **Tests Required:** `tests/unit/test_github_client.py` (with mocked `PyGithub` and URL edge cases).
- **Definition of Done:** Unit tests pass with 100% coverage on URL validation.

### `TASK-007`: Local Git Workspace Manager & Repo Explorer
- **Objective:** Clone target repositories safely and provide bounded file-tree/search utilities.
- **What to Implement:**
  - Create `src/issue_solver/github/workspace.py` with `WorkspaceManager`: `clone_repo(repo_url, run_id)` (shallow clone `--depth 1`), `list_files()`, `read_file_safe(rel_path)`, `apply_unified_diff(diff_text)`, `get_diff()`, and `cleanup(run_id)`.
  - Enforce path traversal checks (`resolve().is_relative_to(workspace_root)`).
- **Expected Files:** `src/issue_solver/github/workspace.py`
- **Dependencies:** `TASK-006`
- **Acceptance Criteria:**
  - Path traversal attempts (`../../etc/passwd`) raise `PatchApplicationError`.
  - `get_diff()` returns accurate unified diff after file edits.
- **Tests Required:** `tests/unit/test_workspace.py` using a temporary local git repo (`tmp_path`).
- **Definition of Done:** All workspace and path-safety tests pass.

### `TASK-008`: Branch, Commit, Push & Pull Request Creator
- **Objective:** Create a feature branch, commit approved changes, push, and open a GitHub PR (never merging).
- **What to Implement:**
  - Extend `src/issue_solver/github/client.py` and `workspace.py` with `create_branch_and_push(branch_name, commit_message)` and `open_pull_request(repo_url, branch_name, title, body, base_branch)`.
  - Enforce branch naming `fix/issue-{issue_number}-{run_id[:8]}`.
- **Expected Files:** `src/issue_solver/github/client.py`, `src/issue_solver/github/workspace.py`
- **Dependencies:** `TASK-006`, `TASK-007`
- **Acceptance Criteria:**
  - Never calls any merge API or pushes to `main`/`master`.
  - PR body includes issue reference (`Closes #{issue_number}`), root cause summary, and test verification status.
- **Tests Required:** `tests/unit/test_pr_creation.py` (mocked GitHub API + local bare git remote).
- **Definition of Done:** Unit tests pass and verify branch protection rules.

---

## Phase 4: Docker Sandbox Runner

### `TASK-009`: Hardened Sandbox Dockerfile
- **Objective:** Create the non-root Docker image used to run untrusted repository tests.
- **What to Implement:**
  - Create `docker/sandbox/Dockerfile` based on `python:3.12-slim` with non-root user `sandboxuser` (`10001:10001`), `git`, `pytest`, and clean `/workspace` directory.
- **Expected Files:** `docker/sandbox/Dockerfile`
- **Dependencies:** `TASK-001`
- **Acceptance Criteria:**
  - Image builds cleanly and `whoami` inside container returns `sandboxuser`.
- **Tests Required:** Manual or `@pytest.mark.docker` build check documented in `TESTING.md`.
- **Definition of Done:** `Dockerfile` lints cleanly and matches `SECURITY.md` non-root requirements.

### `TASK-010`: `docker-py` Sandbox Runner & Output Parser
- **Objective:** Execute test commands inside hardened ephemeral Docker containers.
- **What to Implement:**
  - Create `src/issue_solver/sandbox/runner.py` with `DockerSandboxRunner.run_tests(workspace_path, test_command, timeout_seconds)`.
  - Enforce `read_only=True`, `tmpfs`, `cap_drop=["ALL"]`, `security_opt=["no-new-privileges:true"]`, `network_mode="none"`, `mem_limit`, `nano_cpus`, `pids_limit`, and `finally: container.remove(force=True)`.
  - Create `src/issue_solver/sandbox/parser.py` to truncate long logs and extract failure summaries.
- **Expected Files:** `src/issue_solver/sandbox/runner.py`, `src/issue_solver/sandbox/parser.py`
- **Dependencies:** `TASK-001`, `TASK-009`
- **Acceptance Criteria:**
  - Container always removed on success, failure, or timeout.
  - All security flags from `SECURITY.md` are passed to `client.containers.run()`.
- **Tests Required:** `tests/unit/test_sandbox_runner.py` (mocked `docker.from_env()` verifying security kwargs & cleanup) + `tests/sandbox/test_sandbox_smoke.py` (`@pytest.mark.docker`).
- **Definition of Done:** Unit tests pass in CI; security flags verified by assertion.

---

## Phase 5: LangGraph Agent Workflow & HITL

### `TASK-011`: `AgentState`, LLM Factory & Prompt Templates
- **Objective:** Define LangGraph state, structured output schemas, and provider-agnostic LLM initialization.
- **What to Implement:**
  - Create `src/issue_solver/agent/state.py` (`AgentState` TypedDict matching `API_CONTRACTS.md`).
  - Create `src/issue_solver/agent/llm.py` (`get_chat_model(settings)`).
  - Create `src/issue_solver/agent/prompts.py` for diagnosis/planning, patch generation, and failure analysis.
- **Expected Files:** `src/issue_solver/agent/state.py`, `src/issue_solver/agent/llm.py`, `src/issue_solver/agent/prompts.py`
- **Dependencies:** `TASK-001`
- **Acceptance Criteria:**
  - `AgentState` matches `API_CONTRACTS.md` fields.
- **Tests Required:** `tests/unit/test_prompts.py`
- **Definition of Done:** Unit tests and `mypy src` pass.

### `TASK-012`: Investigation & Patch Nodes (`fetch_issue`, `explore_repo`, `diagnose_and_plan`, `generate_and_apply_patch`)
- **Objective:** Implement the first four nodes of the LangGraph workflow.
- **What to Implement:**
  - Create `src/issue_solver/agent/nodes/investigate.py` and `src/issue_solver/agent/nodes/patch.py`.
  - Record `run_events` at each node transition via `RunRepository`.
- **Expected Files:** `src/issue_solver/agent/nodes/investigate.py`, `src/issue_solver/agent/nodes/patch.py`, `src/issue_solver/agent/nodes/common.py` (shared dependencies, run-event bookkeeping and the safe LLM call used by every node)
- **Dependencies:** `TASK-005`, `TASK-007`, `TASK-011`
- **Acceptance Criteria:**
  - Nodes update `AgentState` and persist `root_cause`, `implementation_plan`, and `diff_patch` to `solve_runs`.
- **Tests Required:** `tests/unit/test_agent_nodes_investigate.py` with `FakeListChatModel`.
- **Definition of Done:** Unit tests pass without real LLM or GitHub calls.

### `TASK-013`: Verification & Retry Nodes (`run_tests_in_sandbox`, `analyze_test_failure`)
- **Objective:** Implement sandbox test execution and bounded retry analysis.
- **What to Implement:**
  - Create `src/issue_solver/agent/nodes/verify.py` with `run_tests_in_sandbox`, `analyze_test_failure`, and `route_after_tests(state)` conditional edge.
- **Expected Files:** `src/issue_solver/agent/nodes/verify.py`
- **Dependencies:** `TASK-010`, `TASK-012`
- **Acceptance Criteria:**
  - Loops back to `generate_and_apply_patch` when `test_passed` is `False` and `retry_count < max_retries`.
  - Routes to `mark_failed` when `retry_count >= max_retries`.
- **Tests Required:** `tests/unit/test_agent_verify_loop.py`
- **Definition of Done:** Retry boundary and routing tests pass.

### `TASK-014`: Human-in-the-Loop Gate & PR Creation Nodes (`await_human_approval`, `create_pr`)
- **Objective:** Implement LangGraph `interrupt()` approval gate and PR creation node.
- **What to Implement:**
  - Create `src/issue_solver/agent/nodes/approval.py` calling `interrupt(...)` and routing to `create_pr` or `mark_rejected`.
  - Create `src/issue_solver/agent/graph.py` wiring the complete `StateGraph` with checkpointer.
- **Expected Files:** `src/issue_solver/agent/nodes/approval.py`, `src/issue_solver/agent/graph.py`
- **Interface notes:** the resume answer is `{"approved": bool, "reviewer": str, "comment": str | None}` (`approved` must be a real boolean). The `await_human_approval` node itself records the `human_approvals` row (once, even if the node re-runs), sets the run to `awaiting_approval` while paused and back to `running` once a person has decided. Callers use `build_graph(deps, checkpointer)`, `initial_state(...)` and `thread_config(run_id)` (which raises LangGraph's step limit so a run with `max_retries=10` is not cut off).
- **Dependencies:** `TASK-005`, `TASK-008`, `TASK-013`
- **Acceptance Criteria:**
  - Graph pauses at `await_human_approval` and resumes cleanly on `Command(resume={"approved": True, ...})`.
  - Rejected runs terminate without pushing or opening a PR.
- **Tests Required:** `tests/integration/test_graph_hitl.py` verifying pause, SQLite checkpoint persistence, and resume for both approve and reject paths.
- **Definition of Done:** Integration tests pass.

---

## Phase 6: FastAPI Service & End-to-End Integration

### `TASK-015`: FastAPI App, Health & Run Submission Endpoints
- **Objective:** Expose `GET /health`, `POST /api/v1/runs`, `GET /api/v1/runs`, `GET /api/v1/runs/{run_id}`, and `GET /api/v1/runs/{run_id}/events`.
- **What to Implement:**
  - Create `src/issue_solver/api/schemas.py`, `src/issue_solver/api/routes/health.py`, `src/issue_solver/api/routes/runs.py`, and `src/issue_solver/api/main.py`.
  - Launch graph execution as a background task on `POST /api/v1/runs`.
- **Expected Files:** `src/issue_solver/api/schemas.py`, `src/issue_solver/api/routes/health.py`, `src/issue_solver/api/routes/runs.py`, `src/issue_solver/api/main.py`
- **Dependencies:** `TASK-005`, `TASK-014`
- **Acceptance Criteria:**
  - Responses match `API_CONTRACTS.md` status codes and schemas.
- **Tests Required:** `tests/integration/test_api_runs.py`
- **Definition of Done:** All API contract tests pass.

### `TASK-016`: Human Approval & Cancellation Endpoints
- **Objective:** Implement `POST /api/v1/runs/{run_id}/approve` and `POST /api/v1/runs/{run_id}/cancel`.
- **What to Implement:**
  - Add approval and cancel handlers in `src/issue_solver/api/routes/runs.py` that validate state (`409 Conflict` if not `awaiting_approval`) and resume the graph via `Command(resume=...)` with the reviewer's answer. The graph's `await_human_approval` node records the `human_approvals` row (see TASK-014), so the handler must not record it a second time.
- **Expected Files:** `src/issue_solver/api/routes/runs.py`, `src/issue_solver/api/schemas.py`
- **Dependencies:** `TASK-015`
- **Acceptance Criteria:**
  - Approving a paused run triggers PR creation and returns `pr_url`.
  - Approving a non-paused run returns `409 Conflict`.
- **Tests Required:** `tests/integration/test_api_approval.py`
- **Definition of Done:** End-to-end API flow (submit -> pause -> approve -> PR) passes with mocked external services.

---

## Phase 7: Real-World Repositories

### `TASK-017`: Per-Run Sandbox Image & Dependency Setup Phase
- **Objective:** Let a run verify its fix in a repository that needs third-party dependencies or a language runtime other than Python (for example Node.js), without weakening the test sandbox.
- **Problem:** The sandbox image holds only Python and pytest, and tests run with no network. Any repository whose tests import an installed package (`requests`, `lodash`, ...) fails with "module not found" before it reaches the bug, so the agent wrongly concludes its patch is bad.
- **What to Implement:**
  - New optional request fields `sandbox_image` and `setup_command` (stored on `solve_runs`, passed through `AgentState`). `sandbox_image` must be the built-in image or listed in the new `ALLOWED_SANDBOX_IMAGES` setting; it is never pulled (a missing image gives a clear "docker pull" message).
  - `DockerSandboxRunner.run_setup(...)`: a separate **install container** that runs `setup_command` once with network access, using the same hardening as the test container (non-root, read-only root fs, `cap_drop=ALL`, `no-new-privileges`, memory/CPU/pids limits, timeout, force-removed) except: the workspace is mounted writable, `.git` is masked with an empty tmpfs so install code cannot modify it, and no secrets are passed. `run_tests` accepts the same image and is otherwise unchanged (still `network_mode="none"`, read-only workspace).
  - New graph node `setup_sandbox` after `diagnose_and_plan`, only when a `setup_command` exists. It runs once per run (not on every retry), reverts changes to tracked files, and hides everything the install created from git (`.git/info/exclude`) so `node_modules`/`.deps` never reach the diff, the file list, `git clean`, or the pull request.
  - The install phase is **off by default**: `SANDBOX_SETUP_ENABLED=false`. A request with `setup_command` while it is off is rejected with `422` and a message saying how to enable it. New settings: `SANDBOX_SETUP_ENABLED`, `SANDBOX_SETUP_TIMEOUT_SECONDS`, `SANDBOX_SETUP_MEM_LIMIT`, `ALLOWED_SANDBOX_IMAGES`.
  - Alembic migration `0002` adding the two nullable columns; docs (`SECURITY.md` documents the one deliberate network exception, `API_CONTRACTS.md`, `DATABASE_DESIGN.md`, `ARCHITECTURE.md`, `TESTING.md`, `README.md`).
- **Out of scope (follow-up tasks):** JUnit/Jest result parsers (non-pytest failures are passed to the model as truncated raw output), JVM builds (Maven/Gradle write `target/`/`build/` during tests, which conflicts with the read-only test mount), private service containers such as a database, a package-registry-only network proxy, and install caching.
- **Expected Files:** `src/issue_solver/sandbox/runner.py`, `src/issue_solver/agent/nodes/setup.py`, `src/issue_solver/agent/graph.py`, `src/issue_solver/agent/state.py`, `src/issue_solver/github/workspace.py`, `src/issue_solver/core/config.py`, `src/issue_solver/db/models.py`, `src/issue_solver/db/repository.py`, `src/issue_solver/api/schemas.py`, `src/issue_solver/api/routes/runs.py`, `src/issue_solver/api/executor.py`, `alembic/versions/0002_sandbox_setup.py`
- **Dependencies:** `TASK-010`, `TASK-013`, `TASK-016`
- **Acceptance Criteria:**
  - Existing behaviour is unchanged when neither new field is sent.
  - The install container has network and a writable workspace but a masked `.git`, no secrets, and all other hardening flags; the test container still has `network_mode="none"` and a read-only workspace.
  - Files created by the install are excluded from `get_diff`, `list_files`, `git clean` and the pushed commit; tracked files the install modified are reverted.
  - A disallowed image, a disabled setup phase, an invalid command, or a failing install gives a clear error (`422` at submit time, or a `failed` run with the install output tail).
  - Setup runs once per run, not once per retry.
- **Tests Required:** new `tests/unit/test_sandbox_setup.py` (runner, image allowlist, settings), `tests/unit/test_workspace_install_artifacts.py`, `tests/unit/test_agent_setup.py`, `tests/integration/test_api_sandbox_options.py`, graph tests appended to `tests/integration/test_graph_hitl.py`, migration tests appended to `tests/integration/test_migrations.py`, request/detail tests in `tests/unit/test_api_schemas.py`; contract-parity tests updated; and a `docker`-marked `tests/sandbox/test_sandbox_setup_live.py`.
- **Definition of Done:** All gates pass, a live run installs a real dependency and verifies a fix in the sandbox, and `SECURITY.md` describes the install-phase exception and its limits.

---

## Phase 8: Web UI & Multi-User Deployment

The UI is a separate single-page app in `web/` (React + Vite + TypeScript + Tailwind) that talks to
the existing API. It is built local-first (no login) in TASK-018 to TASK-020, so each screen can be
used and reviewed immediately. Sharing it with other people needs login, per-user data and a hardened
deployment, which come last (TASK-021 to TASK-023) because they change who owns a run and where it
executes.

### `TASK-018`: Web UI Scaffold, CORS & Home Screen (Submit + Run History)
- **Objective:** A browser UI where a user submits an issue and sees every run with a clear status.
- **What to Implement:**
  - Backend: `CORS_ALLOWED_ORIGINS` setting (comma-separated, `*` refused) wired to FastAPI `CORSMiddleware` (GET/POST, `Content-Type` only, no credentials yet); `issue_title` added to `GET /api/v1/runs` items.
  - `web/`: Vite + React + TypeScript (strict) + Tailwind, `react-router-dom`, typed API client (`VITE_API_BASE_URL`), friendly handling of `422`/`404`/`409`/network errors.
  - Home screen: submit card (repo URL, issue #, collapsible "Advanced": test command, max retries, sandbox image, setup command) with client-side validation that mirrors the server; run history list with colour-coded status pills (Running / Needs approval / PR opened / Failed / Rejected / Cancelled) that refreshes itself; a basic run page that history rows open (filled out in TASK-019/020).
  - CI job for `web/` (install, lint, typecheck, test, build); docs.
- **Expected Files:** `web/**`, `src/issue_solver/core/config.py`, `src/issue_solver/api/main.py`, `src/issue_solver/api/schemas.py`, `.github/workflows/ci.yml`
- **Dependencies:** `TASK-016`, `TASK-017`
- **Acceptance Criteria:**
  - A browser on `http://localhost:5173` can submit a run and see it in the history without CORS errors; an origin not in `CORS_ALLOWED_ORIGINS` is refused.
  - Status pills map every API status; the list refreshes while any run is active.
  - Invalid input is explained next to the field; server errors are shown in plain words; an unreachable API shows a clear banner.
- **Tests Required:** Python: CORS preflight (allowed and refused origin), settings parsing, `issue_title` in the list contract. Web (Vitest + Testing Library): status mapping, validation, request body, history rendering, error handling.
- **Definition of Done:** All Python and web gates pass in CI and the screen works against a real running API.

### `TASK-019`: Live Run Workspace Screen (Progress + AI Reasoning)
- **Objective:** Show what the agent is doing while it works.
- **What to Implement:** `/runs/:id` page that polls `GET /runs/{id}` and `/events`; a step timeline built from the event log (done / running / waiting for approval / tests did not pass / failed / stopped, with the retry attempt "n of max", how long each step took, and the steps still to come); the root cause and implementation plan as Markdown cards (rendered safely, since the text comes from the model); failure banner with a plain-words suggestion for failures it recognises; neutral banners for cancelled and rejected runs; a Cancel button (with a confirmation) for queued and running runs. Polling stops at a final status after one more look, because the server saves a final status a moment before it logs the last event.
- **Dependencies:** `TASK-018`
- **Acceptance Criteria:**
  - The timeline matches the event log for runs with retries, an install phase, a failure, a cancel and an approval pause.
  - A step that was still open when the run ended is shown as stopped, never as in progress.
  - Model-written text can not inject HTML, load images or open links that keep the opener.
  - Cancel cannot be sent twice, and a `409` refreshes the page with the server's answer.
- **Tests Required:** Web tests with event sequences modelled on real runs (timeline logic), the Markdown safety rules, the polling hook (timing, hidden tab, settle look), the cancel flow, and the page itself.

### `TASK-020`: Approval & Pull Request Screen
- **Objective:** Let a person review a patch and decide.
- **What to Implement:**
  - A unified-diff viewer in the style of GitHub's "Files changed": per-file blocks with added/removed/renamed/binary handling, old and new line numbers, a `+`/`−` sign and a screen-reader label on every changed row (colour is never the only signal), and folding of very large files. The parser uses each hunk's line counts, because a removed line such as `-- comment` reads exactly like a `--- file` header.
  - A test panel: Passed/Failed badge, the one-line summary, the image and setup command used, and the full log folded away.
  - A decision box that sits after the diff and the tests: reviewer name (remembered between runs), optional comment, **Approve & open PR** and **Reject**, each behind a confirmation that states what will happen (the branch that will be pushed; that nothing is merged). Limits mirror the API (name 1 to 128, comment up to 2000).
  - Honest handling of the slow approve call: a progress message while the branch is pushed and the PR opened; a second click in the same instant is ignored; after a lost connection or server error the page says the decision may still have gone through and re-checks the run; `409` shows the server's reason and the real state.
  - A result banner with the pull request link, the pushed branch and a reminder that the agent never merges; a failed approval says whether a branch was already pushed.
- **Dependencies:** `TASK-019`
- **Acceptance Criteria:**
  - A run in `awaiting_approval` can be approved or rejected from the UI, and nothing is pushed before the confirmation.
  - A multi-file diff, a new, deleted, renamed and binary file, and a hunk containing `-- ` lines render correctly.
  - Approve and reject can never be sent twice, and the decision box is shown only while a run waits.
- **Tests Required:** Web tests for the diff parser, the diff viewer, the test panel, the reviewer rules, the approve client call and the full decision flow in the page.

### `TASK-021`: GitHub Sign-In & Per-User Runs (backend)
- **Objective:** Users act with their own GitHub account instead of the operator's personal token.
- **What to Implement:**
  - `AUTH_MODE` setting: `local` (default; exactly today's behaviour, no login, the operator's `GITHUB_TOKEN`) or `github`. `github` mode refuses to start unless its settings are complete and valid, and names what is missing.
  - GitHub OAuth authorization-code flow: `GET /auth/login` (random `state`, kept in a short-lived `HttpOnly` cookie), `GET /auth/callback` (constant-time `state` check, code-for-token exchange, identity lookup), `POST /auth/logout`, `GET /auth/me`. After sign-in the browser is sent only to the configured web app URL (no caller-supplied redirect).
  - `users` and `sessions` tables (migration `0003`). The session cookie carries a random 256-bit id; only its SHA-256 hash is stored, so a database leak does not yield live sessions. A new id is issued on every sign-in. Cookie: `HttpOnly`, `SameSite=Lax`, `Secure` (and the `__Host-` prefix) whenever the API is served over https; absolute expiry.
  - The user's GitHub token is stored **encrypted** (Fernet, key from `TOKEN_ENCRYPTION_KEY`), decrypted only in memory when a run needs it, and never returned by the API or written to logs and events. The secret redactor learns GitHub's OAuth token prefixes (`gho_`, `ghu_`, `ghs_`, `ghr_`).
  - `solve_runs.user_id`: every run endpoint is scoped to the signed-in user, and another user's run answers `404` exactly like a missing one. Not signed in is `401`; `/health` stays public.
  - **A signed-in user's run only ever uses that user's token.** In `github` mode the operator's `GITHUB_TOKEN` is never used for a run, and a run without a usable user token fails with a clear "sign in again" message.
  - The reviewer recorded for an approval is the signed-in account, whatever the request body says, so the audit trail cannot be spoofed.
  - CSRF defence for cookie-authenticated unsafe requests: the `Origin` header must be present and be an allowed origin; otherwise `403`. CORS answers with credentials for the named origins only, never `*` (TASK-022: in both modes, because the web app cannot know the mode before it asks `/auth/me`; in `local` mode no cookie means anything, so it grants nothing).
- **Out of scope (TASK-022 and TASK-023):** the login screen and user menu, Docker Compose and PostgreSQL, rate limits, quotas and a user allowlist.
- **Expected Files:** `src/issue_solver/core/crypto.py`, `src/issue_solver/github/oauth.py`, `src/issue_solver/db/auth_repository.py`, `src/issue_solver/api/auth.py`, `src/issue_solver/api/routes/auth.py`, `alembic/versions/0003_users_sessions.py`, plus changes to config, models, repository, schemas, dependencies, executor, `main.py` and `routes/runs.py`.
- **Dependencies:** `TASK-018`
- **Needs from the operator:** a GitHub OAuth App (client id and secret) created in GitHub settings, and a generated encryption key. Both go in `.env`; neither is ever committed.
- **Acceptance Criteria:**
  - With the default settings nothing changes: no login, existing behaviour and tests intact.
  - In `github` mode an unauthenticated request to any run endpoint is `401`, and a user can neither see nor change another user's run.
  - A forged or wrong `state`, a missing `state` cookie, or a GitHub error never creates a session.
  - A cross-site POST with a valid session cookie is refused.
  - The stored token is not readable from the database, and no response, log line o
  \r run event contains a token.
- **Tests Required:** crypto, settings validation, auth repository and sessions, the OAuth client (GitHub mocked), the auth routes (state, cookies, errors, logout), per-user isolation on every run endpoint, CSRF and CORS, the per-user token reaching the run, migration `0003`, and redaction of OAuth tokens.

### `TASK-022`: Login UI, PostgreSQL & Docker Compose
- **Objective:** One command starts the whole product for several users.
- **What to Implement:**
  - **Login in `web/`.** The app asks `GET /auth/me` once at start. In `local` mode nothing changes (no menu, no login). In `github` mode a signed-out visitor sees a "Sign in with GitHub" screen (a full-page navigation to `/auth/login`, never a `fetch`), and a signed-in one sees a user menu (avatar, name, login, **Sign out**). The `?login_error=` codes from the callback (`access_denied`, `invalid_state`, `github_error`) are explained in plain words and removed from the address bar. A `401` from any run call (an expired session) returns the user to the login screen. If `/auth/me` cannot be reached the page says so, with a retry, instead of showing a login screen. The API client sends cookies (`credentials: "include"`) and has a distinct `unauthorized` error. The approval box says "Approving as @login" in `github` mode, because the server ignores any name typed there.
  - **Default API address** is `http://localhost:8000` (was `127.0.0.1`): a session cookie set for one host is not sent to the other, so sign-in could not work with the old default.
  - **`SANDBOX_HOST_WORKSPACE_ROOT`** (optional). Test containers are started through the Docker daemon, which resolves a bind-mount source on the *host*. When the API itself runs in a container its workspace path means nothing to the daemon, so this setting says where `WORKSPACE_ROOT` lives on the host. Unset (the default) changes nothing.
  - **Images:** `docker/api/Dockerfile` (Python 3.12, git, non-root, no secrets in layers) and `docker/web/Dockerfile` (Vite build, then non-root nginx with a single-page-app fallback; `VITE_API_BASE_URL` is a build argument because Vite bakes it in).
  - **`docker-compose.yml`:** `db` (PostgreSQL, never published), `sandbox-image` (builds `issue-solver-sandbox:latest` once), `api` (waits for a healthy database, runs `alembic upgrade head`, then uvicorn), `web`. Ports are published on `127.0.0.1` only. Named volumes for the database; a host folder for workspaces. Health checks on `db`, `api` and `web`. Required secrets use `${VAR:?message}` so a missing one stops `up` with a clear message.
  - **PostgreSQL is tested, not assumed:** the migrations run against a real PostgreSQL in CI (`TEST_POSTGRES_URL`) and in a compose run, and the schema they build is compared with the models.
  - **Docs:** `DEPLOYMENT.md` (step by step, including OAuth App settings, the Docker-socket warning and how to upgrade), `.env.example` section, `SECURITY.md`, `ARCHITECTURE.md`, `README.md`.
- **Out of scope (TASK-023):** rate limits, quotas, allowlist, request size limits, security headers, and a real answer to the Docker socket. The compose file mounts the socket and says so plainly; it is for a trusted machine, not the open internet.
- **Expected Files:** `web/src/{auth,components,pages,api}/**`, `web/src/App.tsx`, `docker/api/Dockerfile`, `docker/api/entrypoint.sh`, `docker/web/{Dockerfile,nginx.conf}`, `docker-compose.yml`, `.dockerignore`, `.gitattributes`, `DEPLOYMENT.md`, `src/issue_solver/core/config.py`, `src/issue_solver/sandbox/runner.py`, `.github/workflows/ci.yml`
- **Dependencies:** `TASK-021`
- **Needs from the operator:** nothing new for local use. For a deployment: a `.env` with `POSTGRES_PASSWORD`, `WORKSPACE_HOST_DIR` (an absolute folder), and the sign-in settings from TASK-021.
- **Acceptance Criteria:**
  - `docker compose up --build` on a machine with Docker and a valid `.env` brings up a working app at `http://localhost:5173`; migrations are applied on start and re-running is harmless.
  - The sandbox mounts the run's real folder when the API runs in a container (not an empty one).
  - In `github` mode a signed-out visitor cannot see a run screen; signing out returns to the login screen; an expired session does too.
  - Local mode looks and behaves as before.
  - The database port is not reachable from the host; no published port is bound to anything but `127.0.0.1`; no secret is in an image layer or in `docker-compose.yml`.
- **Tests Required:** Python: the host-path translation (including a Windows-style host path), its validation, the Dockerfiles and compose file (static rules), migrations on PostgreSQL (when `TEST_POSTGRES_URL` is set). Web: client (`credentials`, `401`, `getMe`, `logout`), auth state and gate, login screen and every error code, user menu, sign-out, expired session, `/auth/me` unreachable, approval box identity.
- **Definition of Done:** all gates pass in CI (including PostgreSQL), and the compose stack was started for real and checked.

### `TASK-023`: Hardening Before Public Exposure
- **Objective:** Make it safe enough to put on the internet, and say plainly what is still not safe.
- **What to Implement:**
  - **Who:** `ALLOWED_GITHUB_USERS` (logins or numeric ids; empty means anyone). A refused account gets no session and no stored token, and sees `not_allowed`. It is checked at sign-in *and* on every request, so removing a name locks that person out at once.
  - **How much, per user** (`github` mode; `local` mode is one trusted operator and is not limited): a sliding-window rate limit for reads, for writes and, per client address, for the sign-in routes (`429` with `Retry-After`); run quotas for runs in progress per user, runs per day per user, and runs in progress overall. A run left `queued` or `running` by a restart can never finish, so on start such runs are marked failed; otherwise they would hold a quota slot for ever.
  - **What the server accepts:** a request body limit (`413`, also for a body that lies about or hides its length); `API_DOCS_ENABLED=false` removes `/docs`, `/redoc` and `/openapi.json`.
  - **What it sends:** security headers on every API response (`nosniff`, no framing, no referrer, `no-store` on data, HSTS over https, a locked-down CSP except on the docs pages), and on the web app a strict Content-Security-Policy that names only its own files, GitHub's picture host and the API's address (set at build time).
  - **Install phase:** stays off unless `SANDBOX_SETUP_ENABLED=true`; enabling it in `github` mode logs a warning at start (strangers' install scripts get network access).
  - **The Docker socket:** `SANDBOX_RUNTIME` (for example `runsc`, gVisor) for the test containers; an optional `docker-compose.proxy.yml` overlay in which the API has no socket and reaches Docker only through a filtering proxy; and a written answer (rootless Docker, a separate machine, gVisor, the proxy) with what each does and does not protect against.
  - **Audit log:** append-only `audit_log` table (migration `0004`) for sign-in, refused sign-in, sign-out, run created, approved, rejected and cancelled, with who, when, which run and the outcome; `GET /api/v1/audit` returns the caller's own entries. A failed audit write is logged loudly and never blocks the action.
  - **Web:** `429` and `413` explained in plain words, `not_allowed` on the login screen.
- **Not in scope:** a user-management screen, roles, per-IP limiting of the data routes (do that at the reverse proxy), limits shared between several API processes, and inspecting the contents of Docker API calls.
- **Expected Files:** `src/issue_solver/api/limits.py`, `api/middleware.py`, `core/allowlist.py`, `db/audit_repository.py`, `alembic/versions/0004_audit_log.py`, `docker-compose.proxy.yml`, `docker/web/nginx.conf`, `docker/web/Dockerfile`, plus changes to config, models, repository, routes, `main.py`, `runner.py`, and the web client and login screen.
- **Dependencies:** `TASK-022`
- **Acceptance Criteria:**
  - With default settings in `local` mode nothing a single operator does is refused.
  - In `github` mode a user over a limit or quota gets `429` with a plain reason and `Retry-After`, other users are unaffected, and the limits cannot be dodged by sending requests in parallel.
  - An account not on the allowlist can neither sign in nor keep using an existing session.
  - An oversized body is refused before it is read in full.
  - Every API response carries the security headers; the built web app runs with its CSP with no violations.
  - Approvals, rejections and cancellations are in the audit log with the right person, and one user cannot read another's entries.
  - With the proxy overlay the API container has no Docker socket, and a real test run still works.
- **Tests Required:** Python: limiter (window, keys, parallel callers, memory bound), quotas (each limit, races, other users, local mode), allowlist (parsing, sign-in, existing sessions), size limit (header, streamed, exact boundary), headers, docs switch, orphaned runs, audit (every action, ownership, failure tolerance), migration `0004` on SQLite and PostgreSQL, `SANDBOX_RUNTIME`, Dockerfile, nginx and compose static rules. Web: `429`/`413` messages and the `not_allowed` message.
- **Definition of Done:** all gates pass in CI, the stack was run for real with and without the proxy overlay, the web app was checked in a real browser for CSP violations, and the new security code survived a mutation check.
