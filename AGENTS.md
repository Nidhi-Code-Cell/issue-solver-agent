# Agent Instructions (`AGENTS.md`)

You are working on the **GitHub Issue Solver AI Agent** repository (`Python 3.12+`, `LangGraph`, `FastAPI`, `Docker`, `SQLAlchemy`).

---

## Mandatory Workflow for Every Task

Follow these 12 steps in order for every task you implement:

1. **Read Project Documentation:** Before touching any code, read `PROJECT_BRIEF.md`, `ARCHITECTURE.md`, `TECH_STACK.md`, `SECURITY.md`, `TESTING.md`, `API_CONTRACTS.md`, `DATABASE_DESIGN.md`, and the target task in `TASKS.md`.
2. **Understand the Task & Inspect Code:** Verify task dependencies in `TASKS.md` and inspect all existing files in `src/issue_solver/` and `tests/` related to the task.
3. **Create an Implementation Plan:** Outline the exact files to create/modify, functions/classes to add, and tests to write *before* writing code.
4. **Implement Only the Selected Task:** Keep changes strictly scoped to the selected task ID. Do not implement future tasks or unrelated refactors.
5. **Write and Run Relevant Tests:** Write unit/integration tests as specified in `TASKS.md` and `TESTING.md`. Run:
   - `pytest -m "not docker"`
   - `ruff check src tests`
   - `ruff format --check src tests`
   - `mypy src`
6. **Fix Failures and Verify:** Resolve all test, lint, formatting, and type-checking failures before proceeding.
7. **Review for Security and Quality:** Check changes against `SECURITY.md` (no host execution of untrusted code, no secret logging, path traversal validation, strict Docker hardening flags, no auto-merge logic).
8. **Update Documentation if Needed:** Update `TASKS.md` or relevant docs if interfaces or file paths changed within scope.
9. **Create a Separate Feature Branch:** Never commit directly to `main`. Create a descriptive branch such as `feat/task-001-config`.
10. **Commit, Push, and Open a Pull Request:** Use conventional commits (e.g., `feat(core): implement settings and exceptions (TASK-001)`), push the branch, and open a PR using `.github/pull_request_template.md`.
11. **Wait for GitHub Actions CI Checks:** Monitor `.github/workflows/ci.yml` checks on the PR and report the exact results to the user.
12. **Never Merge or Bypass Protection:** **NEVER** merge a Pull Request, approve your own PR, or bypass branch protection rules. Only a human may review and merge into `main`.

---

## Coding Standards

- Use **Python 3.12+** type annotations on all functions, methods, and return types.
- Use **Pydantic v2** for data validation and API/settings schemas.
- Keep functions small, single-purpose, and free of duplicated logic.
- Mock all external network, LLM, GitHub API, and Docker calls in unit/integration tests.
