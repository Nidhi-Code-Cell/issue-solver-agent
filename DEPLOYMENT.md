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

### What you can do about it, from weakest to strongest

None of these is free, and none makes it safe to give strangers a login on a machine that holds
anything you care about. They stack: use as many as you can.

| Option | What it protects against | What it does **not** protect against | Cost |
| :--- | :--- | :--- | :--- |
| **The socket proxy** (`docker-compose.proxy.yml`, below) | A flaw in the API that runs a command inside another container, makes volumes or networks, builds images, or reads system information. | A flaw that asks Docker to *create a container* with the host's disk mounted or extra privileges. The proxy sees which call was made, not what is in it. It also allows pulling an image. | Low: one extra container. |
| **gVisor or Kata** (`SANDBOX_RUNTIME`, below) | A hostile repository's tests escaping from their container into the host's kernel. | A flaw in the API itself. It only hardens the *test* containers. | Medium: install the runtime on the Docker host. Some test suites behave differently under it. |
| **Rootless Docker** | Almost everything above: if the Docker daemon itself runs as an ordinary user, "control of Docker" is only control of that user, not of the machine. | Reading that user's files, and using their network. | Medium: set up Docker rootless; no ports below 1024, some features missing. |
| **A separate machine for the tests** (`DOCKER_HOST=ssh://...` or `tcp://...` over TLS) | Everything: the API host never has a Docker daemon of its own, and the machine that does holds nothing but throwaway test runs. | Anything on the test machine itself. | Higher: a second machine, and the workspace folders must be on both (see the note on `SANDBOX_HOST_WORKSPACE_ROOT`). |

If you only do one thing beyond "a machine I trust": **use rootless Docker, or a machine that holds
nothing else.** If you do not control who signs in, do both of those and use `ALLOWED_GITHUB_USERS`.

### Using the socket proxy

```
docker compose -f docker-compose.yml -f docker-compose.proxy.yml up --build -d
```

The API container then has no socket, and `DOCKER_HOST` points at `docker-proxy`, a small container
that holds the socket (read-only) and passes on only what the sandbox runner does: create, start,
wait for, read the logs of, kill and remove a container, and check that an image exists. It is on
a private network shared only with the API. It was checked for real: a test run works through it
(a passing test, a failing one, and one killed for running too long), and starting a command in a
container, listing or creating volumes and networks, building an image, reading system information
and reaching the swarm are all refused. The image is pinned by digest, so a moved tag cannot change it.

To check what it refuses yourself, once it is running:

```
docker compose exec api python -c "import docker; c = docker.from_env(); print(c.volumes.list())"
```

That should fail with a "403 Forbidden" error, not list volumes. Starting a command inside a
container is refused the same way. What it does *not* stop is creating a container with extra
privileges: the proxy sees that a container is being created, not what is asked of it. That is the
limit described in the table above, and why the proxy is a reduction and not a fix.

### Using gVisor (or Kata)

Install the runtime on the Docker host following its own guide (for gVisor:
<https://gvisor.dev/docs/user_guide/install/>), check that `docker run --runtime=runsc hello-world`
works, then set in `.env`:

```
SANDBOX_RUNTIME=runsc
```

and restart. Every test container, and the install phase if you turn it on, then runs under it.
If a repository's tests fail only under gVisor, that is a compatibility gap in the runtime, not
a sign that something is broken here.

### Putting the tests on another machine

Set `DOCKER_HOST` for the API container to the other machine's Docker (`ssh://user@host`, or
`tcp://host:2376` with TLS client certificates mounted in, as the Docker documentation describes)
and remove the socket mount. Docker resolves the workspace folder **on that machine**, so
`WORKSPACE_HOST_DIR`/`SANDBOX_HOST_WORKSPACE_ROOT` must name a folder that exists on it with the
clone in it (a shared network folder, mounted at the same path on both). This needs thought
for your network, which is why it is described here and not shipped as a ready-made file.

## Limits, quotas and who may sign in

These protect a shared server from one person using it all up, and from people you did not invite.
They apply only with `AUTH_MODE=github`. Without sign-in there is one trusted operator and nothing
is limited. All of them are in `.env` (see `.env.example`); `0` switches a limit off.

| Setting | Default | What it does |
| :--- | :--- | :--- |
| `ALLOWED_GITHUB_USERS` | empty (anyone) | Comma separated GitHub logins or ids: `octocat,id:583231`. Anyone else is turned away at sign-in. Prefer ids for people you rely on: a login can be given up and claimed by someone else. |
| `MAX_ACTIVE_RUNS_PER_USER` | 2 | Runs one person may have working at once (waiting or running). A run waiting for a decision does not count. |
| `MAX_RUNS_PER_USER_PER_DAY` | 20 | Runs one person may start in 24 hours, whatever became of them. |
| `MAX_ACTIVE_RUNS_TOTAL` | 4 | Runs the whole server works on at once. Size this to your machine: each run uses a clone, an LLM call and a test container. |
| `RATE_LIMIT_READS_PER_MINUTE` | 300 | Requests that only look (the page refreshes itself, so this is generous). |
| `RATE_LIMIT_WRITES_PER_MINUTE` | 20 | Requests that change something (start, approve, cancel). |
| `RATE_LIMIT_AUTH_PER_MINUTE` | 30 | Sign-in attempts per client address. |
| `MAX_REQUEST_BYTES` | 65536 | The largest request the API reads (this limit applies without sign-in too). |
| `API_DOCS_ENABLED` | true | Set to `false` on a server others can reach: it removes `/docs`, `/redoc` and `/openapi.json`. |

A person over a limit gets a plain message and a `Retry-After` header; nobody else is affected.

**Things to know:**

- **The counters live in the API's memory.** They start again from zero when you restart it, and
  they are not shared between several API processes. This project runs one process, so that is
  fine; if you run more, put the limits in the reverse proxy as well.
- **Removing someone from `ALLOWED_GITHUB_USERS` takes effect at once** for open sessions, after
  you edit `.env` and restart the API (`docker compose up -d`). Their data stays; they just cannot
  get in.
- **A server restart stops runs that were working.** They are marked failed with a clear message
  when the API starts again, so they do not hold a quota place for ever. A run waiting for a
  decision is left alone.
- **Behind a reverse proxy**, the API sees the proxy as the client for the sign-in limit. Tell
  uvicorn to trust the forwarding header from your proxy only, by adding a line to `.env`:
  `FORWARDED_ALLOW_IPS=<the proxy's address or network>` (for example `172.18.0.0/16`; uvicorn
  reads this variable itself). Never `*`: that would let anyone claim to be anyone, and defeat the
  limit. Until you set it, the sign-in limit counts all visitors together.

## The audit log

Everything that matters later is written to the `audit_log` table, and to the API's log: signing
in, being turned away, signing out, starting a run, approving or rejecting a patch (with who, the
outcome and the pull request), and cancelling. Each person can read their own entries:

```
GET /api/v1/audit
```

To read everything as the operator:

```
docker compose exec db psql -U issue_solver issue_solver -c "SELECT created_at, action, actor_login, run_id, detail FROM audit_log ORDER BY id DESC LIMIT 50"
```

The application only ever adds rows. That is a promise of the code, not of the database: someone
with access to the database can change them. If you need more, give the API's database user no
`UPDATE` or `DELETE` on this table. Writing an entry never stops the action it describes; if the
write fails, the failure is logged loudly and the entry is still in the API's log.

## Sharing it with other people

Right now only this machine can open it. To let other people use it you need a real address with
https, because the sign-in only works properly that way (the session cookie is marked secure).

**Before you do, go through this list. Every item is there because of something concrete.**

- [ ] `AUTH_MODE=github`, so that nobody uses your own GitHub token.
- [ ] `ALLOWED_GITHUB_USERS` set to the people you invite. Empty means *any* GitHub account in the
      world may sign in and start runs (the API logs a warning at start-up if so).
- [ ] `API_DOCS_ENABLED=false`, so the API does not publish a map of itself.
- [ ] `SANDBOX_SETUP_ENABLED` left `false`. Turned on, a repository's install commands run with
      network access, on behalf of whoever you let in.
- [ ] The limits in "Limits, quotas and who may sign in" set for your machine, in particular
      `MAX_ACTIVE_RUNS_TOTAL`.
- [ ] The Docker socket handled: **at least** rootless Docker or a machine that holds nothing else,
      plus the proxy overlay. See "The Docker socket". Read the table; the proxy alone is not enough.
- [ ] A reverse proxy with a real certificate in front (steps below), which also adds
      `Strict-Transport-Security` for the web app (the API adds its own over https).
- [ ] Rate limiting at the proxy too, for the traffic that never reaches the API's own counters
      (unsigned requests are refused cheaply, but not for free).
- [ ] A backup of the database that you have restored at least once.
- [ ] `docker compose logs api` read once after a few days, for the "Rate limit reached", "Sign-in
      refused" and "audit" lines.

**Steps:**

1. Put a reverse proxy with a certificate (Caddy, nginx, Traefik) in front of the two published
   ports. The browser must reach the web app and the API on addresses you control, for example
   `https://solver.example.com` and `https://solver-api.example.com`.
2. Change the GitHub OAuth App's callback to `https://solver-api.example.com/auth/callback`.
3. In `.env`: `OAUTH_REDIRECT_URL=https://solver-api.example.com/auth/callback`,
   `WEB_APP_URL=https://solver.example.com`, `CORS_ALLOWED_ORIGINS=https://solver.example.com`,
   `PUBLIC_API_URL=https://solver-api.example.com`.
4. `docker compose up --build -d` (the web app has to be rebuilt for the new API address: its
   Content-Security-Policy names the API, and that is fixed when the image is built).

The two addresses must share a parent domain (as above), or the browser will not send the cookie.

**What this is, and is not.** With the list done, this is a reasonable setup for a small team that
you know. It is **not** a service you should offer to the public: a person you let in can still
make your machine clone repositories and run their test suites, each run costs you LLM calls, and
the Docker risk above is reduced, not gone.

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
| `docker/web/Dockerfile`, `nginx.conf`, `security-headers.inc` | The web image: a static build served by unprivileged nginx, with a Content-Security-Policy that names the API (set at build time) |
| `docker-compose.proxy.yml` | Optional overlay: the API loses the Docker socket and uses a filtering proxy instead (a reduction, not a fix) |
| `docker/sandbox/Dockerfile` | The image tests run in (built by the `sandbox-image` service) |
| `.dockerignore` | Keeps `.env`, `.git`, data and clones out of every image |
| `.env` (yours, not in git) | All secrets and settings; `.env.example` explains them |
