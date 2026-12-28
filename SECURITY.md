# Security & Sandboxing Policy

Executing AI-generated patches against untrusted third-party repositories requires strict isolation and least-privilege controls.

---

## 1. Docker Sandbox Hardening Rules

Every test execution inside `src/issue_solver/sandbox/` **must** enforce the following `docker-py` container constraints:

| Control | Setting | Purpose |
| :--- | :--- | :--- |
| **Non-root User** | `USER 10001:10001` (in Dockerfile) | Prevents root privilege inside container. |
| **Read-Only Root FS** | `read_only=True` | Prevents modification of system binaries or container layers. |
| **Ephemeral `tmpfs`** | `tmpfs={"/tmp": "size=64M,noexec,nosuid,nodev"}` | Allows temporary test files without persistent writes or binary execution in `/tmp`. |
| **Capability Dropping** | `cap_drop=["ALL"]` | Strips all Linux kernel capabilities. |
| **No Privilege Escalation** | `security_opt=["no-new-privileges:true"]` | Blocks `setuid`/`setgid` privilege escalation. |
| **Network Isolation** | `network_mode="none"` | Prevents data exfiltration, SSRF, and external network calls during tests. |
| **Resource Limits** | `mem_limit="512m"`, `nano_cpus=1_000_000_000`, `pids_limit=64` | Mitigates memory exhaustion and fork bombs. |
| **Execution Timeout** | `container.wait(timeout=settings.sandbox_timeout_seconds)` | Prevents infinite loops; container is force-removed in `finally`. |
| **Workspace Mount** | Mount only the single `run_id` workspace directory | Never mount host `/` or other runs' workspaces. |

These rules apply to the **test container** with no exception: whichever image a run uses, tests
get no network and see the workspace read-only.

### 1a. Optional dependency install phase (the one deliberate exception)

Real repositories need third-party packages, and a container with no network cannot download
them. A run may therefore carry a `setup_command` (for example `npm ci`) that runs **once, before
the tests, in a separate install container**. This is the only place in the system where
untrusted code runs with network access, so it is opt-in and bounded:

| Control | Install container | Why |
| :--- | :--- | :--- |
| **Switch** | Off unless `SANDBOX_SETUP_ENABLED=true`; a request using it while off gets `422` | An operator must accept the risk knowingly. |
| **Network** | `network_mode="bridge"` (the only difference that widens exposure) | Package managers must reach a registry. |
| **Same as tests** | `read_only=True`, `cap_drop=["ALL"]`, `no-new-privileges`, memory/CPU limits, `privileged=False`, timeout, force-removed | The install is as constrained as the tests, apart from the rows below. |
| **User** | Non-root. On Linux the host's own non-root user (so files can be deleted afterwards); otherwise `10001:10001`. Never root. | Files it writes must not be undeletable by the host. |
| **Workspace** | Mounted read-write (dependencies are installed into it) | Without it nothing could be installed. |
| **`.git`** | Hidden behind an empty `tmpfs` | Install code cannot plant hooks or config that git later runs on the host, nor read the clone's remote URL. |
| **Secrets** | None. Only the fixed `CONTAINER_ENV` is passed. | A package script must not be able to steal tokens or API keys. |
| **After the install** | Tracked files it changed are reset; everything it created is added to `.git/info/exclude` | Install output never reaches the diff, a retry's `git clean`, or the pull request. |
| **Images** | Only the built-in image or `ALLOWED_SANDBOX_IMAGES`; never pulled automatically | An API caller cannot make the host run an arbitrary image. |

**Residual risks (read before enabling):** the install container has *unrestricted* outbound
network, so a malicious or typo-squatted package named in a repository's dependency files could
send out whatever it can read inside the container (the cloned source, which is already in the
repository, but nothing else: no tokens, no host files). It can also use CPU and bandwidth until
its timeout. Install scripts (`postinstall`, `setup.py`) execute here by design. Mitigations to add
later: a package-registry-only network proxy, wheels-only installs, and a pinned image digest.

Use this feature only on repositories you trust to the level of "I would run `npm ci` on my own
laptop", and keep the API on `127.0.0.1` (it has no authentication).

---

## 2. GitHub & Git Safety Rules

1. **Never Auto-Merge:** The agent must **never** call GitHub's merge API, approve its own PRs, or push directly to `main` / `master`.
2. **Branch Naming:** Always push to a dedicated feature branch: `fix/issue-{issue_number}-{run_id[:8]}`.
3. **Token Scope:** Use a fine-grained GitHub PAT scoped only to target repositories with `Contents: Read & Write`, `Issues: Read`, and `Pull Requests: Read & Write` (no admin or workflow-bypass permissions).
4. **URL Validation:** Validate `repo_url` against an allowlist pattern (`^https://github\.com/[\w.-]+/[\w.-]+/?$`) to prevent SSRF or arbitrary `file://` / `ssh://` git clone injection.

---

## 2a. Sign-in with GitHub (`AUTH_MODE=github`)

By default (`AUTH_MODE=local`) the server has no login and uses the operator's `GITHUB_TOKEN`: that is for
one person on one machine, and the API must stay on `127.0.0.1`. To let several people use it, switch to
`AUTH_MODE=github`. The rules below then apply, and each has a test.

| Property | How it is enforced |
| :--- | :--- |
| **Everyone acts as themselves** | A run clones, pushes and opens its pull request with the *signed-in user's own* GitHub token. The operator's `GITHUB_TOKEN` is never used for a run in this mode, even if it is set; a run with no usable owner token fails with "sign in again". |
| **Runs are private** | Every run endpoint is limited to the signed-in user's runs. Someone else's run answers `404`, byte for byte like a run that does not exist, so its existence is not revealed. Runs with no owner are visible to nobody. Not signed in is `401`. `/health` stays public. |
| **The reviewer is who you are** | The `reviewer` recorded with an approval is the signed-in account. Whatever name a request sends is ignored, so a decision cannot be signed with another person's name. |
| **Tokens are encrypted at rest** | Fernet (AES-128-CBC + HMAC) with `TOKEN_ENCRYPTION_KEY`, which exists only in the server's environment. A copy of the database cannot be used to act as a user. The token is decrypted in memory only when a run needs it, and is never returned by the API. A key that is malformed, or is an obvious placeholder (for example all `A`), is refused at start-up. |
| **Sessions** | A random 256-bit cookie value; the database stores only its SHA-256, so a database copy contains no live session. A new value is issued at every sign-in (a value planted beforehand never becomes a login). Cookie: `HttpOnly`, `SameSite=Lax`; over https also `Secure` and the `__Host-` prefix. Absolute expiry (`SESSION_TTL_HOURS`, default 24). Logout deletes the session on the server. |
| **Sign-in cannot be hijacked** | `GET /auth/login` makes a random `state` and keeps it in a short-lived `HttpOnly` cookie; `GET /auth/callback` compares it in constant time and refuses the attempt, *before* contacting GitHub, if it is missing or different. It is single use. The browser is only ever sent to GitHub, and afterwards to `WEB_APP_URL`: no redirect target is taken from the request. |
| **No cross-site requests** | A cookie is attached to any request to this site, including ones started by another site's page. Every state-changing request must carry an `Origin` header naming the web app or the API itself; anything else, and a missing `Origin`, is `403` before any lookup. CORS allows credentials only for the origins in `CORS_ALLOWED_ORIGINS`, never `*`. |
| **Input from GitHub is untrusted** | The account id, username, name and avatar address are validated before use. Error messages are fixed sentences: they never contain a token, a code, or GitHub's own words. |
| **Secrets in logs** | The redactor knows GitHub's OAuth token shapes (`gho_`, `ghu_`, `ghs_`, `ghr_`) and the configured client secret, encryption key and Gemini key. |

**Scope.** The default `GITHUB_OAUTH_SCOPE=public_repo` lets the agent open pull requests on **public**
repositories only. Set `repo` to allow private ones; that gives the agent full read and write access to every
private repository of every user who signs in, so grant it deliberately.

**Cookies and sites.** `SameSite=Lax` cookies are sent on requests the browser considers *same-site*. The web
app and the API must therefore share a site: use `localhost` for both in development
(`http://localhost:5173` and `http://localhost:8000`, not `127.0.0.1`), and in production either one origin
behind a reverse proxy or two sub-domains of the same domain.

**Residual risks.** Sign-in does not by itself make the server safe to expose: it still runs the repository's
tests in Docker on behalf of anyone who can sign in, can be flooded with runs, and has no user allowlist or
quota (TASK-023). Anyone with a GitHub account can sign in. A stolen session cookie (for example from a user's
own infected machine) acts as that user until it expires or they sign out. Revoke access at any time from
GitHub: Settings, Applications, Authorized OAuth Apps.

### 2b. Running the API in a container (`docker-compose.yml`)

| Concern | What is done | What remains |
| :--- | :--- | :--- |
| **The Docker socket** | The API container mounts `/var/run/docker.sock` to start test containers. Whoever controls the socket controls Docker, which is root on the host. The compose file and `DEPLOYMENT.md` say so in plain words. | A flaw in the API (not in the tested code) would give root on the host. Replacing the raw socket with a restricted proxy, or tests on a separate machine, is TASK-023. Until then: a trusted machine only. |
| **Exposure** | Every published port is bound to `127.0.0.1`. The database is not published at all. | Reaching it from other machines needs a reverse proxy with https, after TASK-023. |
| **Secrets** | `.env` is excluded from every build (`.dockerignore`); settings reach the API as environment variables when it starts; no image has a secret in a layer; the compose file holds no secret value (required ones are `${VARIABLE:?}`). The test containers still get no environment. | Docker `inspect` shows the API's environment to anyone with Docker access. |
| **Privileges** | `api` and `web` run as non-root users, with a read-only root filesystem, `cap_drop: ALL` and `no-new-privileges`. | The API user is in the socket's group, which is the risk above. |
| **Bind-mount path** | `SANDBOX_HOST_WORKSPACE_ROOT` makes the runner mount the run's folder by its *host* path; only the run's own folder name is taken from inside the container, after the single-directory check. | The setting is trusted configuration, validated as a plain absolute path with no `..`. |
| **Database** | A password from `.env` (`${POSTGRES_PASSWORD:?}`), a named volume, the migrations tested on a real PostgreSQL. | Backups are the operator's job (`DEPLOYMENT.md`). |

---

## 3. Secret & Prompt Injection Protections

- **No Secrets in Containers:** Never pass `GITHUB_TOKEN`, LLM API keys, or `.env` files into the Docker sandbox environment.
- **No Secrets in Logs or DB:** Redact tokens/keys from structured logs, `run_events`, and exception tracebacks.
- **Untrusted Issue Text:** Treat GitHub issue bodies, comments, and repo file contents as untrusted data. Never execute shell commands parsed directly from issue text.
- **Path Traversal Prevention:** Validate all file paths generated by the LLM against the resolved workspace root (`Path.resolve().is_relative_to(workspace_root)`).
