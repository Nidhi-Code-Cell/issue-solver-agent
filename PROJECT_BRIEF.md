# Project Brief: GitHub Issue Solver AI Agent

## 1. Problem Statement

Triaging and fixing well-scoped GitHub issues (bug fixes, small enhancements, test additions) consumes significant engineering time. However, fully autonomous coding agents that push or merge unverified code directly into `main` introduce unacceptable security, correctness, and stability risks.

This project builds a **supervised, sandboxed AI agent** that automates the investigation, patching, and test-verification loop while keeping a **human engineer strictly in control** of approving and merging changes.

---

## 2. Project Goals

Given a GitHub repository URL and an issue number, the system must:

1. **Fetch Issue Context:** Retrieve the issue title, body, labels, and comments from GitHub.
2. **Explore the Codebase:** Clone the repository into a temporary workspace and locate relevant files, functions, and dependencies.
3. **Diagnose Root Cause:** Analyze the issue and codebase to identify the probable root cause.
4. **Plan Before Coding:** Produce a clear, structured implementation plan before generating edits.
5. **Apply Code Changes:** Generate and apply targeted patches to the local workspace.
6. **Verify in Isolation:** Execute the repository's test suite inside a hardened, network-isolated Docker container.
7. **Iterate on Failure:** Analyze test failures, refine the patch, and retry up to a configurable `max_retries` limit.
8. **Pause for Human Approval:** Persist workflow state and wait for an explicit human decision (`approve` or `reject`) once tests pass.
9. **Open a Pull Request:** After approval, create a feature branch, commit, push, and open a GitHub Pull Request linking the issue.
10. **Trigger CI Checks:** Rely on GitHub Actions to run automated CI checks on the opened PR.

---

## 3. Scope

### In Scope (MVP)
- FastAPI REST service to submit solve runs, inspect progress/diffs/logs, and submit human approvals.
- LangGraph stateful workflow with persistent checkpointing (`SqliteSaver` for local/dev, `PostgresSaver` for production).
- GitHub REST API integration for reading issues and creating branches/PRs.
- Docker SDK (`docker-py`) sandbox runner for executing untrusted repository tests safely.
- Structured audit trail of run events, plans, test results, and approval decisions.
- Configurable retry limits, timeouts, and LLM provider settings.

### Out of Scope (Non-Goals for MVP)
- **Automatic PR merging** (strictly prohibited by design).
- Multi-repository / monorepo cross-repo PRs.
- Web frontend UI (API-first design; clients can use Swagger UI `/docs` or `curl`).
- Arbitrary shell execution on the host machine for untrusted repo code (all test execution must occur inside Docker).
- Multi-tenant SaaS billing, OAuth login, or RBAC (single-operator / local-first deployment for MVP).

---

## 4. Success Criteria

- A user can trigger a solve run via `POST /api/v1/runs` with a repo URL and issue number.
- The agent reliably pauses at `awaiting_approval` after tests pass in Docker, surviving process restarts via LangGraph checkpoints.
- Upon `POST /api/v1/runs/{run_id}/approve`, the agent creates a feature branch and opens a well-formatted PR that triggers GitHub Actions CI.
- All unit and integration tests for the agent itself pass in CI with >= 80% coverage on core modules.
