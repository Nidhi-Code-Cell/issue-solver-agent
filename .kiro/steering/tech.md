---
inclusion: always
name: tech-stack
description: Technology stack, Python conventions, and library choices
---

# Technology Stack Steering

- **Language:** Python 3.12+ with strict type hints (`mypy src`).
- **API:** FastAPI + Pydantic v2 + `pydantic-settings`.
- **Orchestration:** LangGraph (`StateGraph`, `interrupt()`, `Command(resume=...)`) with `SqliteSaver` (dev) and `PostgresSaver` (prod).
- **Persistence:** SQLAlchemy 2.0 + Alembic (`solve_runs`, `run_events`, `human_approvals`).
- **GitHub:** `PyGithub` for REST API + `GitPython` / `subprocess` git for local workspace operations.
- **Sandboxing:** `docker` (`docker-py`) with hardened container constraints.
- **Quality Tools:** `ruff check`, `ruff format --check`, `mypy src`, `pytest`.
