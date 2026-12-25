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

### Sandbox image build check (TASK-009)

`docker/sandbox/Dockerfile` is verified in two ways:

1. **Static checks (no Docker, run in CI):** `tests/unit/test_sandbox_dockerfile.py` parses the
   Dockerfile and asserts the `SECURITY.md` rules: `python:3.12-slim`, final `USER 10001:10001`,
   `git` and `pytest` installed, `/workspace` owned by the sandbox user, no `COPY`/`ADD`, no
   secrets.
2. **Live build check (needs Docker Desktop running):** `tests/sandbox/test_sandbox_image.py`
   builds the image and runs it under the full hardening flags (read-only root, tmpfs `/tmp`,
   no capabilities, no network). It confirms `whoami` returns `sandboxuser`, UID/GID are
   `10001`, `pytest` runs a mounted workspace, and the root filesystem is read-only.

Manual build and smoke check:

```bash
docker build -t issue-solver-sandbox:latest docker/sandbox
docker run --rm issue-solver-sandbox:latest whoami   # -> sandboxuser
```

### Sandbox runner smoke tests (TASK-010)

`tests/sandbox/test_sandbox_smoke.py` runs `DockerSandboxRunner` against real Docker with
hostile test files (infinite loop, memory hog, fork bomb, network and filesystem writes, host
secrets). Build the image first, then run:

```bash
docker build -t issue-solver-sandbox:latest docker/sandbox
pytest -m docker tests/sandbox/test_sandbox_smoke.py
```

The unit tests in `tests/unit/test_sandbox_runner.py` mock `docker.from_env()` and assert that
every `SECURITY.md` flag is passed and that the container is always removed.

### Dependency install phase tests (TASK-017)

- **Unit / integration (no Docker, run in CI):** `tests/unit/test_sandbox_setup.py` (every container flag of
  the install and test containers, the image allowlist, the user choice), `tests/unit/test_workspace_install_artifacts.py`
  (real git: install leftovers stay out of the diff, file list and pushed commit; names with `*`, `[`, `#`),
  `tests/unit/test_agent_setup.py` (the node and its routing), `tests/integration/test_api_sandbox_options.py`
  (`422` at submit time, values stored and shown), install tests in `tests/integration/test_graph_hitl.py`
  (runs once, survives a retry, never reaches the PR) and migration `0002` in `tests/integration/test_migrations.py`.
- **Live Docker checks (local):** `pytest -m docker tests/sandbox/test_sandbox_setup_live.py` needs Docker and the
  sandbox image. It checks the real containers: the install has a network interface and the tests only `lo`, `.git`
  is hidden, no root, no capabilities, no host secrets, the install timeout.
- **Mutation check:** deliberately weakening each security-relevant line (network mode, mounts, `.git` mask,
  allowlist, escaping, routing) must make at least one test fail.
