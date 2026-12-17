# Testing Strategy & CI Requirements

## 1. Testing Pyramid

| Test Level | Location | Scope & Tools | Run in CI? |
| :--- | :--- | :--- | :--- |
| **Unit Tests** | `tests/unit/` | Pure logic, Pydantic schemas, prompt builders, diff parsers, path validators. Mocked LLM, GitHub, and Docker SDK. | Yes (every PR) |
| **Integration Tests** | `tests/integration/` | FastAPI routes (`httpx.AsyncClient` / `TestClient`), SQLite DB + Alembic migrations, LangGraph `SqliteSaver` pause/resume with mocked LLM & sandbox. | Yes (every PR) |
| **Sandbox Smoke Tests** | `tests/sandbox/` | Real `docker-py` execution against a tiny fixture repo (marked `@pytest.mark.docker`). | Optional / local & nightly |

---

## 2. Mocking & Isolation Rules

- **No Real Network or LLM Calls in Unit/Integration Tests:**
  - Mock `BaseChatModel` using `FakeListChatModel` or `unittest.mock.AsyncMock`.
  - Mock `PyGithub` / GitHub client responses using deterministic JSON fixtures under `tests/fixtures/`.
  - Mock `docker.from_env()` in unit/integration tests so CI runners without Docker-in-Docker remain fast and reliable.
- **Database Isolation:** Integration tests must use an isolated temporary SQLite database (`tmp_path / "test.db"`) per test function.

---

## 3. Coverage & Quality Gates

All Pull Requests must pass the following checks in `.github/workflows/ci.yml`:

1. **Linting:** `ruff check src tests`
2. **Formatting:** `ruff format --check src tests`
3. **Type Checking:** `mypy src`
4. **Test Suite & Coverage:** `pytest --cov=src/issue_solver --cov-report=term-missing`
   - Minimum target coverage: **80%** on `src/issue_solver/`.

---

## 4. Local Test Commands

```bash
# Run all unit and integration tests (excluding live Docker tests)
pytest -m "not docker"

# Run with coverage report
pytest -m "not docker" --cov=src/issue_solver --cov-report=term-missing

# Run live Docker sandbox tests (requires Docker daemon running)
pytest -m docker
```
