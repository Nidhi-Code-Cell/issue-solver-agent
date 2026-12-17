---
name: implement-task
description: Implement a specific TASK-XXX from TASKS.md following the 12-step AGENTS.md workflow. Use when asked to implement, build, or work on a task ID.
---

# Implement Task Workflow

When the user asks to implement a task (e.g., `/implement-task TASK-001`):

1. **Read Context:** Open `TASKS.md` and locate `$ARGUMENTS`. Read the referenced architecture, API, DB, security, and testing docs.
2. **Check Dependencies:** Verify that all prerequisite tasks listed in `Dependencies` are already implemented in `src/issue_solver/`.
3. **Inspect Existing Code:** Read relevant files in `src/issue_solver/` and `tests/`.
4. **Plan First:** Present a concise implementation plan (files to create/edit, key classes/functions, tests to write) before editing.
5. **Implement Scope Only:** Write only the code required for the selected task.
6. **Write & Run Tests:** Add the required tests and run:
   - `pytest -m "not docker"`
   - `ruff check src tests`
   - `ruff format --check src tests`
   - `mypy src`
7. **Security & Quality Review:** Verify compliance with `SECURITY.md` (no secrets leaked, path validation, sandbox flags, no auto-merge).
8. **Prepare PR:** Hand off to `/open-pr` (or follow steps 9–12 of `AGENTS.md`) to branch, commit, push, open a PR, and wait for CI without merging.
