---
inclusion: always
name: project-structure
description: Repository layout and module boundaries
---

# Project Structure Steering

Keep all application code under `src/issue_solver/` with strict module boundaries:

- `src/issue_solver/core/` — Settings, logging (with secret redaction), domain exceptions.
- `src/issue_solver/db/` — SQLAlchemy models, session factory, repositories, LangGraph checkpointer factory.
- `src/issue_solver/github/` — GitHub URL validation, `PyGithub` client, local git workspace manager.
- `src/issue_solver/sandbox/` — `docker-py` container runner and test output parser.
- `src/issue_solver/agent/` — LangGraph `AgentState`, LLM factory, prompts, nodes, and `StateGraph`.
- `src/issue_solver/api/` — FastAPI app, v1 routes, Pydantic API schemas.
- `tests/unit/`, `tests/integration/`, `tests/sandbox/` — Mirrors `src/issue_solver/`.
- `docker/sandbox/` — Hardened non-root Dockerfile for test execution.
