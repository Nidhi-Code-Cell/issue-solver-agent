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

## 3. Secret & Prompt Injection Protections

- **No Secrets in Containers:** Never pass `GITHUB_TOKEN`, LLM API keys, or `.env` files into the Docker sandbox environment.
- **No Secrets in Logs or DB:** Redact tokens/keys from structured logs, `run_events`, and exception tracebacks.
- **Untrusted Issue Text:** Treat GitHub issue bodies, comments, and repo file contents as untrusted data. Never execute shell commands parsed directly from issue text.
- **Path Traversal Prevention:** Validate all file paths generated by the LLM against the resolved workspace root (`Path.resolve().is_relative_to(workspace_root)`).
