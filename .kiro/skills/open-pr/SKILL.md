---
name: open-pr
description: Create a feature branch, commit changes, push, open a GitHub Pull Request, and check CI status without merging. Use when a task implementation and tests are complete.
---

# Open Pull Request Workflow

1. **Verify Clean Checks:** Confirm `pytest -m "not docker"`, `ruff check src tests`, `ruff format --check src tests`, and `mypy src` all pass.
2. **Create Feature Branch:** Ensure you are not on `main`. Create a branch like `feat/task-XXX-short-name`.
3. **Commit Changes:** Stage only task-related files and commit with a conventional commit message (e.g., `feat(db): add SQLAlchemy models and session factory (TASK-003)`).
4. **Push & Open PR:** Push the branch to `origin` and open a Pull Request against `main` using `.github/pull_request_template.md`.
5. **Wait for CI:** Check GitHub Actions `.github/workflows/ci.yml` status on the PR and report the result.
6. **Stop:** Never merge the PR or bypass branch protection. Leave merging to the human reviewer.
