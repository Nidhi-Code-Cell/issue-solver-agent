# Technology Stack

This stack prioritizes simplicity, strong typing, official LangGraph/FastAPI support, and incremental implementability.

---

## 1. Core Stack Summary

| Layer | Technology | Version / Target | Rationale |
| :--- | :--- | :--- | :--- |
| **Language** | Python | 3.12+ | First-class ecosystem for LangGraph, FastAPI, Docker SDK, and GitHub automation. |
| **Agent Framework** | LangGraph (`langgraph`) | 0.3+ | Native cyclic graphs for test-fix retry loops, `interrupt()` for HITL, and built-in `SqliteSaver`/`PostgresSaver` checkpointing. |
| **LLM Integration** | `langchain-anthropic` / `langchain-openai` | Latest | Provider-agnostic chat model interface via LangChain `BaseChatModel`, making model switching a config change. |
| **Web API** | FastAPI + Uvicorn | 0.115+ | Async-ready, automatic OpenAPI/Swagger docs, native Pydantic v2 validation. |
| **Data Validation** | Pydantic v2 & `pydantic-settings` | 2.x | Strict schema validation for API contracts, agent structured outputs, and `.env` configuration. |
| **Database ORM** | SQLAlchemy 2.0 + Alembic | 2.0+ | Clean async/sync ORM with trivial switch between SQLite (dev) and PostgreSQL (prod). |
| **Checkpoint Store** | `langgraph-checkpoint-sqlite` / `postgres` | Latest | Official LangGraph persistence for pausing at `interrupt()` across process restarts. |
| **GitHub Client** | `PyGithub` + `GitPython` (or `subprocess` git) | Latest | Clean REST wrapper for issues/PRs (`PyGithub`) paired with reliable local clone/branch/commit operations. |
| **Sandbox Runtime** | Docker Engine + `docker` (`docker-py`) | 7.x | Programmatic container creation with strict `read_only`, `cap_drop`, `network_mode="none"`, and resource limits. |
| **Testing** | `pytest`, `pytest-asyncio`, `pytest-cov`, `httpx` | Latest | Standard Python test runner with FastAPI `TestClient` / `AsyncClient` support. |
| **Linting & Formatting** | `ruff` + `mypy` | Latest | Fast all-in-one linter/formatter (`ruff`) and static type checker (`mypy`). |
| **Dev Assistant** | Kiro CLI (`kiro-cli`) | Latest | Spec-driven & steering-guided development workflow. |

---

## 2. Key Architectural Decisions & Trade-offs

### Why SQLite for Dev + PostgreSQL for Prod?
- **SQLite** requires zero external services to start developing and testing locally.
- **PostgreSQL** is supported via the same SQLAlchemy models and LangGraph's `PostgresSaver` when deploying to multi-worker or production environments.

### Why `docker-py` Instead of Subprocess `docker` CLI?
- `docker-py` provides typed Python exceptions (`ContainerError`, `APIError`), explicit parameter passing (avoiding shell injection), and clean `finally: container.remove(force=True)` lifecycle guarantees.

### Why API-First Without a Frontend for MVP?
- FastAPI's built-in Swagger UI (`/docs`) lets developers and reviewers trigger runs, inspect payloads, and submit approvals immediately without frontend build overhead.
