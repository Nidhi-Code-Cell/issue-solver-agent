---
inclusion: always
name: product-overview
description: Core product goals, scope, and safety boundaries for the GitHub Issue Solver AI Agent
---

# Product Steering

- **Goal:** Build a supervised AI agent that fetches a GitHub issue, explores the repo, diagnoses the root cause, patches code, runs tests in an isolated Docker container, pauses for human approval via LangGraph `interrupt()`, and opens a Pull Request.
- **Hard Safety Rule:** The agent must **never** auto-merge a PR, push directly to `main`, or bypass branch protection.
- **Incremental Delivery:** Implement only one task at a time from `TASKS.md` (`TASK-001` through `TASK-016`). Do not jump ahead or bundle unrelated tasks.
