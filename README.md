# GitHub Issue Solver AI Agent

An AI-powered **GitHub Issue Solver Agent** built with **Python**, **LangGraph**, **FastAPI**, **Docker**, and **Kiro CLI**. Given a GitHub repository URL and an issue number, the agent investigates the codebase, diagnoses the root cause, plans and applies a fix, verifies it inside an isolated Docker sandbox, pauses for **human approval**, and opens a Pull Request—without ever merging automatically.

---

## Key Capabilities

- **Issue & Context Ingestion:** Fetches issue description, labels, and discussion comments via the GitHub REST API.
- **Codebase Exploration & Root-Cause Analysis:** Clones the target repository into an isolated workspace and identifies relevant files, symbols, and dependencies.
- **Iterative Fix & Sandbox Verification:** Generates code changes and runs tests inside a hardened, network-isolated Docker container with automatic retry up to a configurable limit.
- **Human-in-the-Loop (HITL) Gate:** Uses LangGraph `interrupt()` and persistent checkpoints to pause after tests pass, requiring explicit human approval before any branch is pushed or PR is opened.
- **Safe PR Creation:** Creates a feature branch, commits changes, pushes, and opens a GitHub Pull Request so GitHub Actions CI can run. **Never merges a PR automatically.**

---

## Documentation Map

| Document | Purpose |
| :--- | :--- |
| [PROJECT_BRIEF.md](PROJECT_BRIEF.md) | Problem statement, goals, scope, and non-goals |
| [ARCHITECTURE.md](ARCHITECTURE.md) | System architecture, LangGraph state machine, and component boundaries |
| [TECH_STACK.md](TECH_STACK.md) | Selected technologies, versions, and rationale |
| [TASKS.md](TASKS.md) | Phased implementation roadmap with task-level acceptance criteria |
| [AGENTS.md](AGENTS.md) | Mandatory workflow instructions for Kiro CLI |
| [SECURITY.md](SECURITY.md) | Docker sandboxing rules, secret handling, and GitHub safety boundaries |
| [DEPLOYMENT.md](DEPLOYMENT.md) | One-command start with Docker Compose (PostgreSQL, web, API), the Docker socket, limits, the audit log, and a checklist before sharing |
| [TESTING.md](TESTING.md) | Unit, integration, sandbox, and CI testing strategy |
| [API_CONTRACTS.md](API_CONTRACTS.md) | FastAPI endpoints, request/response schemas, and agent interfaces |
| [DATABASE_DESIGN.md](DATABASE_DESIGN.md) | Relational schema and LangGraph checkpointer persistence |

---

## Prerequisites

- **Python** 3.12+
- **Docker** Engine / Docker Desktop (for isolated test execution)
- **Git** 2.40+
- **Kiro CLI** (`kiro-cli`) for AI-assisted incremental development
- **GitHub Personal Access Token** (or GitHub App token) with `repo` scope for target repositories
- **LLM API Key** (e.g., Anthropic or OpenAI, configured via environment variables)

---

## Quick Start (Development Setup)

1. **Clone the repository and configure environment variables:**
   ```bash
   cp .env.example .env
   # Edit .env with your GITHUB_TOKEN and LLM API key
   ```

2. **Create a virtual environment and install dependencies:**
   ```bash
   python -m venv .venv
   # Linux/macOS: source .venv/bin/activate
   # Windows PowerShell: .venv\Scripts\Activate.ps1
   pip install -e ".[dev]"
   ```

3. **Start working with Kiro CLI:**
   ```bash
   kiro-cli
   ```
   Follow the task roadmap in [TASKS.md](TASKS.md) starting from `TASK-001`. Kiro CLI automatically loads [AGENTS.md](AGENTS.md) and `.kiro/steering/` rules.

---

## Running the API

1. Fill in `.env` (copy `.env.example`): a real `GITHUB_TOKEN`, and the API key for your `LLM_PROVIDER`
   (for example `GEMINI_API_KEY`). A run fails immediately, with a clear message, if either is missing.
2. Create the database tables, then start the server (Docker Desktop must be running for tests):
   ```bash
   alembic upgrade head
   uvicorn issue_solver.api.main:app --host 127.0.0.1 --port 8000
   ```
3. Open the interactive docs at <http://127.0.0.1:8000/docs>, or use `curl`:
   ```bash
   curl -X POST http://127.0.0.1:8000/api/v1/runs -H "Content-Type: application/json" \
        -d '{"repo_url": "https://github.com/owner/repo", "issue_number": 42}'
   curl http://127.0.0.1:8000/api/v1/runs/<run_id>          # status, plan, diff, test output
   curl http://127.0.0.1:8000/api/v1/runs/<run_id>/events   # step-by-step log
   curl http://127.0.0.1:8000/health
   ```
   A run stops at `awaiting_approval` once the tests pass. Nothing is pushed until you decide:
   ```bash
   # approve: pushes a fix/issue-N-... branch and opens a pull request (it is never merged)
   curl -X POST http://127.0.0.1:8000/api/v1/runs/<run_id>/approve -H "Content-Type: application/json" \
        -d '{"approved": true, "reviewer": "your-name", "comment": "Looks good"}'
   # reject: ends the run without pushing anything ("approved": false)
   # cancel a run that is still queued or working:
   curl -X POST http://127.0.0.1:8000/api/v1/runs/<run_id>/cancel
   ```

> **No authentication.** The MVP is single-operator and local-first, so keep the server bound to
> `127.0.0.1`. Do not expose it to a network.

### Repositories that need dependencies or another language

The default sandbox has only Python and pytest, and tests run with no network. For a repository
whose tests import installed packages, a run can name an image and a one-time install command:

1. Read `SECURITY.md` section 1a, then opt in by adding to `.env` (and restarting the server):
   ```
   SANDBOX_SETUP_ENABLED=true
   ALLOWED_SANDBOX_IMAGES=node:20-slim
   ```
2. Pull the image yourself (it is never pulled for you): `docker pull node:20-slim`
3. Submit the run with the extra fields:
   ```json
   {"repo_url": "https://github.com/owner/node-repo", "issue_number": 7,
    "sandbox_image": "node:20-slim", "setup_command": "npm ci", "test_command": "npm test"}
   ```
   For extra Python packages use the default image and install into the repository folder:
   `"setup_command": "pip install --target .deps -r requirements.txt"`,
   `"test_command": "env PYTHONPATH=.deps pytest"`.

The install runs once, in a separate container that has network access; the tests still run with
none. Anything the install creates is kept out of the diff and the pull request. Not supported
yet: Maven/Gradle builds, JUnit/Jest result summaries (the model sees the raw test output), and
tests that need a database or other service.

---

## Web UI

A browser front end lives in `web/` (React, TypeScript, Tailwind). It talks to the API above, so start
the API first.

1. Install Node.js 22.22 or newer (24 is what CI uses): <https://nodejs.org>
2. In a second terminal:
   ```bash
   cd web
   npm install
   npm run dev
   ```
3. Open <http://localhost:5173>. Enter a repository and issue number, press **Solve Issue**, and
   follow the run from the history list. Opening a run shows a live checklist of what the agent is
   doing (fetching the issue, exploring, diagnosing, patching, testing in Docker, waiting for you),
   its reasoning (root cause and plan), and a **Cancel run** button while it is queued or running.

The API allows the browser origins listed in `CORS_ALLOWED_ORIGINS` (default: the dev server above).
If the UI runs somewhere else, add its origin to `.env` and restart the API. To point the UI at an API on
another address, create `web/.env.local` with `VITE_API_BASE_URL=http://host:8000`.

When the server runs with `AUTH_MODE=github`, the UI shows a **Sign in with GitHub** screen first and a
menu with your name and **Sign out** afterwards. With the default `AUTH_MODE=local` there is no login and
the UI looks as it always did. Open the UI at `http://localhost:5173` (not `127.0.0.1`) so the session
cookie is sent.

### Everything in containers

`docker compose up --build` starts the web app, the API and a PostgreSQL database together. Read
[DEPLOYMENT.md](DEPLOYMENT.md) first: it lists what `.env` needs and explains what the Docker socket
means for the machine it runs on.

When the tests pass, the run page shows the change as a colour diff (like GitHub's "Files changed"), the
Docker test result with its full log, and a **Your decision** box at the bottom. Enter your name, add an
optional comment, then **Approve & open PR** (pushes a `fix/issue-N-...` branch and opens a pull request) or
**Reject** (pushes nothing). Both ask you to confirm first. The pull request is never merged for you: do that
on GitHub.

Checks for the UI: `npm run lint`, `npm run typecheck`, `npm test`, `npm run build` (all run in CI).

---

## Letting several people sign in with GitHub

By default there is no login: one person on one machine, using the `GITHUB_TOKEN` in `.env`. To let other people
use the agent **with their own GitHub accounts** (their pull requests, their repositories, their runs, invisible to
each other), turn on sign-in. Read `SECURITY.md` section 2a first.

1. **Create a GitHub OAuth App** (only you can do this): GitHub, Settings, Developer settings, OAuth Apps,
   **New OAuth App**.
   - Homepage URL: `http://localhost:5173`
   - Authorization callback URL: `http://localhost:8000/auth/callback`
   - Register it, copy the **Client ID**, then **Generate a new client secret** and copy it at once (GitHub shows
     it only once). Never paste the secret anywhere except your `.env`.
2. **Make an encryption key** for storing users' GitHub tokens:
   ```bash
   python -c "from issue_solver.core.crypto import generate_key; print(generate_key())"
   ```
   Keep it safe: if it is lost or changed, every user simply signs in again.
3. **Add to `.env`** (see `.env.example`):
   ```
   AUTH_MODE=github
   GITHUB_OAUTH_CLIENT_ID=<client id>
   GITHUB_OAUTH_CLIENT_SECRET=<client secret>
   OAUTH_REDIRECT_URL=http://localhost:8000/auth/callback
   TOKEN_ENCRYPTION_KEY=<the key from step 2>
   WEB_APP_URL=http://localhost:5173
   ```
   `GITHUB_OAUTH_SCOPE` defaults to `public_repo` (pull requests on public repositories). Set `repo` to allow
   private ones; that gives the agent full access to every private repository of every user who signs in.
4. Apply the database change and restart the API: `alembic upgrade head`, then start `uvicorn` as before. The server
   refuses to start, and says what is missing, if any value above is absent or invalid.
5. **Use `localhost`, not `127.0.0.1`,** for both the web app and the API (`http://localhost:5173`,
   `http://localhost:8000`). Browsers only send the sign-in cookie between pages of the same site.
6. Open <http://localhost:8000/auth/login>, allow access on GitHub, and you are signed in. Check with
   <http://localhost:8000/auth/me>. The API page <http://localhost:8000/docs> now works as you.

> **The web UI has a sign-in screen.** In `github` mode it shows **Sign in with GitHub** first, then a menu with your
> name and **Sign out**. The API page <http://localhost:8000/docs> also works as you once you are signed in.

In `github` mode a run always uses the token of the person who started it, never your `GITHUB_TOKEN`; the reviewer
recorded with an approval is the signed-in account; and nobody can see or change another person's run.

**Before you let other people in**, set who may, and how much (all in `.env`, see `.env.example`):

- `ALLOWED_GITHUB_USERS=octocat,id:583231` limits sign-in to the people you name. Left empty, **any GitHub account**
  can sign in and start runs.
- Each person is limited to 2 runs at once, 20 a day, and 20 changes a minute, and the server as a whole to 4 runs at
  once (`MAX_ACTIVE_RUNS_PER_USER`, `MAX_RUNS_PER_USER_PER_DAY`, `RATE_LIMIT_WRITES_PER_MINUTE`,
  `MAX_ACTIVE_RUNS_TOTAL`). Someone over a limit is told why and when to try again.
- `API_DOCS_ENABLED=false` hides `/docs` on a server others can reach.
- `GET /api/v1/audit` shows you your own history: sign-ins, runs, approvals, rejections.

Read [DEPLOYMENT.md](DEPLOYMENT.md), especially **"The Docker socket"** and the checklist under **"Sharing it with
other people"**, before you put this anywhere other people can reach.

---

## Safety Guarantee

> **Human-in-the-Loop Enforcement:** The agent is strictly prohibited from merging Pull Requests, pushing directly to `main`, or bypassing branch protection rules. Every PR requires human review and passing GitHub Actions CI checks.
