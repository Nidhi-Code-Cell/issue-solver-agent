# Deployment guide

This starts the whole product (web app, API, PostgreSQL database) with one command, for you and
for other people who sign in with GitHub. It is meant for **a machine you trust**: your own
computer, or a server only you and your team can reach. Read [the Docker socket
warning](#the-docker-socket-read-this-first) before you put it anywhere else.

Running it only for yourself, without Docker Compose? You do not need this file: see the
[README](README.md). Nothing here changes how that works.

## What you get

| Service | Address | What it is |
| :--- | :--- | :--- |
| `web` | <http://localhost:5173> | The browser app |
| `api` | <http://localhost:8000> | The API (interactive docs at `/docs`) |
| `db` | not reachable from outside | PostgreSQL. Only the API container can talk to it. |
| `sandbox-image` | none | Builds the image the tests run in, then stops |

The web app and API are published on `127.0.0.1` only. People on your network cannot reach them
until you deliberately put something in front (see [Sharing it](#sharing-it-with-other-people)).

## Before you start

You need:

- Docker with Compose v2 (`docker compose version`). Docker Desktop on Windows or macOS, or Docker
  Engine on Linux.
- A GitHub OAuth App (the sign-in), and an LLM key (for example `GEMINI_API_KEY`).
- Your `.env` file, in the project folder (copy `.env.example` to `.env` if you have none).

## Step by step

### 1. Make the sign-in (GitHub OAuth App)

Skip this to run without sign-in (`AUTH_MODE=local`): then there is no login, and the stack uses
the single `GITHUB_TOKEN` from `.env`. Only do that on a machine nobody else can reach.

1. Open <https://github.com/settings/developers>, then **OAuth Apps**, then **New OAuth App**.
2. **Homepage URL:** `http://localhost:5173`
3. **Authorization callback URL:** `http://localhost:8000/auth/callback`
4. Register it, copy the **Client ID**, then **Generate a new client secret** and copy that at once
   (GitHub shows it once).

### 2. Fill in `.env`

Add these lines (the compose section at the end of `.env.example` explains each one):

```
# The database password. Letters and digits only. Make one:
#   python -c "import secrets; print(secrets.token_hex(24))"
POSTGRES_PASSWORD=<the value you made>

# A folder on this machine for the agent's clones. Create it first (step 3). Absolute path.
WORKSPACE_HOST_DIR=C:\issue-solver\work          # Windows
# WORKSPACE_HOST_DIR=/srv/issue-solver/work      # Linux or macOS

# Sign-in
AUTH_MODE=github
GITHUB_OAUTH_CLIENT_ID=<from step 1>
GITHUB_OAUTH_CLIENT_SECRET=<from step 1>
OAUTH_REDIRECT_URL=http://localhost:8000/auth/callback
WEB_APP_URL=http://localhost:5173
TOKEN_ENCRYPTION_KEY=<make one, see below>
GITHUB_OAUTH_SCOPE=public_repo        # use "repo" if people need private repositories

# The AI model
GEMINI_API_KEY=<your key>
```

Make the encryption key in Python's interactive prompt (type the lines one at a time):

```
python
>>> from issue_solver.core.crypto import generate_key
>>> print(generate_key())
>>> exit()
```

Keep `.env` out of git (it already is) and never paste it into a chat or an issue.

**Linux only**, two more lines so the folder stays yours and the API may use Docker:

```
APP_UID=1000        # the output of: id -u
APP_GID=1000        # the output of: id -g
DOCKER_GID=998      # the output of: stat -c %g /var/run/docker.sock
```

Docker Desktop on Windows and macOS needs neither.

### 3. Create the workspace folder

Create the folder you named in `WORKSPACE_HOST_DIR`, as yourself, so it belongs to you:

```
mkdir C:\issue-solver\work          # Windows (PowerShell)
mkdir -p /srv/issue-solver/work     # Linux or macOS
```

This matters most on **Linux**. Compose is told not to create the folder, so it stops with `bind source
path does not exist` if you forgot. If Docker made it instead, it would belong to root and the API
(which runs as you) could not write to it. **Docker Desktop (Windows, macOS) behaves differently:** it
creates a missing folder itself and starts anyway, so a typo in `WORKSPACE_HOST_DIR` quietly gives you
a new, empty folder somewhere you did not intend. Check the path before you start.

### 4. Start

```
docker compose up --build
```

The first start downloads and builds everything, which takes several minutes. Then:

- `sandbox-image` builds `issue-solver-sandbox:latest` and exits (that is normal).
- `db` starts, and the API waits until it is healthy.
- The API applies the database migrations, then starts. You will see
  `Applying database migrations...` in its log.

Open <http://localhost:5173>. You see the **Sign in with GitHub** screen.

To run it in the background, use `docker compose up --build -d`, and `docker compose logs -f api`
to follow the API.

### 5. Check it works

```
docker compose ps                         # api, db and web should say "healthy"
curl http://localhost:8000/health         # {"status":"ok", ... "database":"connected","docker":"available"}
```

- `"docker":"unavailable"` means the API cannot reach the Docker socket (see Troubleshooting).
  The app still opens, but every run fails at the testing step.
- Sign in, start a run on a repository you own, and watch it. Approve it only when you are happy
  with the patch. The agent never merges anything.

## Day to day

| To... | Run |
| :--- | :--- |
| Stop everything | `docker compose down` |
| Start again | `docker compose up -d` |
| See the API log | `docker compose logs -f api` |
| Update after pulling new code | `docker compose up --build -d` |
| Change a setting in `.env` | `docker compose up -d` (it recreates the API) |
| Change `PUBLIC_API_URL` | `docker compose up --build -d` (it is built into the web app) |

**Upgrading:** pull the new code and run `docker compose up --build -d`. The API applies new
migrations by itself when it starts. Back up first if the data matters (below).

### Backups

Everything that matters is in the `pgdata` volume. To save a copy of the database:

```
docker compose exec db pg_dump -U issue_solver issue_solver > backup.sql
```

To restore it into an empty database: `docker compose exec -T db psql -U issue_solver issue_solver < backup.sql`.

`docker compose down` keeps your data. **`docker compose down -v` deletes the database.**

## The Docker socket (read this first)

To test a patch, the API starts a short-lived container. For that it needs to talk to Docker, and
the compose file gives it `/var/run/docker.sock`. **Whoever controls that socket controls Docker,
and so controls this machine as root.**

What that means in practice:

- The test containers are locked down (no network, read-only, no privileges, small limits). That
  protects you from the code being tested.
- It does **not** protect you from a flaw in the API itself. If someone found a way to make the API
  run Docker commands of their choosing, they would be root on this host.
- This is why the stack is published on `127.0.0.1` only, and why this guide says "a machine you
  trust".

Do not put this on the open internet as it is. The next hardening step (rate limits, quotas, an
allowlist of users, and replacing the raw socket with a restricted one or a separate machine for
tests) is a separate piece of work (TASK-023 in `TASKS.md`).

## Sharing it with other people

Right now only this machine can open it. To let other people use it you need a real address with
https, because the sign-in only works properly that way (the session cookie is marked secure).

1. Put a reverse proxy with a certificate (Caddy, nginx, Traefik) in front of the two published
   ports. The browser must reach the web app and the API on addresses you control, for example
   `https://solver.example.com` and `https://solver-api.example.com`.
2. Change the GitHub OAuth App's callback to `https://solver-api.example.com/auth/callback`.
3. In `.env`: `OAUTH_REDIRECT_URL=https://solver-api.example.com/auth/callback`,
   `WEB_APP_URL=https://solver.example.com`, `CORS_ALLOWED_ORIGINS=https://solver.example.com`,
   `PUBLIC_API_URL=https://solver-api.example.com`.
4. `docker compose up --build -d` (the web app has to be rebuilt for the new API address).

The two addresses must share a parent domain (as above), or the browser will not send the cookie.
**Do this only after the hardening work above.** Every person who signs in gets to run code
(through the agent) on your machine's Docker.

## Troubleshooting

| You see | Cause and fix |
| :--- | :--- |
| `Set POSTGRES_PASSWORD in .env` | The variable is missing. Add it (step 2). |
| `Set WORKSPACE_HOST_DIR in .env` | Same, for the folder. |
| `bind source path does not exist` | Linux only: create the folder first (step 3). On Docker Desktop this error does not appear; a wrong path silently makes a new empty folder. |
| API exits at start with `AUTH_MODE=github needs these settings` | One of the sign-in lines in `.env` is missing; the message names it. |
| API log: `password authentication failed` | `POSTGRES_PASSWORD` was changed after the database was first created. Change it back, or `docker compose down -v` (this deletes the data). |
| `/health` says `"docker":"unavailable"` on Linux | Set `DOCKER_GID` to the group of `/var/run/docker.sock` (step 2), then `docker compose up -d`. |
| Runs fail with `no tests ran` | `WORKSPACE_HOST_DIR` is not the real location of the folder the API writes to. Use the absolute path on this machine, exactly. |
| Sign-in goes back to the login screen | You opened `127.0.0.1` somewhere. Use `localhost` everywhere (web, API, OAuth App). |
| `?login_error=invalid_state` | The sign-in took longer than 10 minutes, or was started in another tab. Try again. |
| The web app shows "Cannot reach the Issue Solver API" | `PUBLIC_API_URL` does not match where the API really is. Fix it and rebuild with `--build`. |
| A password with `@`, `/` or `:` breaks the database URL | Use letters and digits only (the `token_hex` command above). |

## What is where

| File | Purpose |
| :--- | :--- |
| `docker-compose.yml` | The four services, their health checks and what they may do |
| `docker/api/Dockerfile`, `entrypoint.sh`, `healthcheck.py` | The API image; the entrypoint applies migrations, then starts it |
| `docker/web/Dockerfile`, `nginx.conf` | The web image: a static build served by unprivileged nginx |
| `docker/sandbox/Dockerfile` | The image tests run in (built by the `sandbox-image` service) |
| `.dockerignore` | Keeps `.env`, `.git`, data and clones out of every image |
| `.env` (yours, not in git) | All secrets and settings; `.env.example` explains them |
