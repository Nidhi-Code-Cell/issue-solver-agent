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
