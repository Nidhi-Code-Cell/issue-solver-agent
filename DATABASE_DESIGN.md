# Database Design & State Persistence

The system uses a dual-persistence strategy:
1. **Application Tables (SQLAlchemy 2.0 + Alembic):** Store queryable run metadata, audit events, diffs, and human approval records.
2. **LangGraph Checkpointer (`SqliteSaver` / `PostgresSaver`):** Store internal graph snapshots keyed by `thread_id = run_id` so `interrupt()` pauses survive process restarts.

---

## 1. Entity-Relationship Overview

```text
users (1) -------------< (N) solve_runs (1) --------< (N) run_events
  |                              |
  +--------< (N) sessions        +------------------< (N) human_approvals
```

`solve_runs.user_id` is empty for runs made without sign-in (local mode, and rows older than migration `0003`).

---

## 2. Table Definitions

### `solve_runs`
Stores the lifecycle and latest artifacts of each issue-solving run.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `String(36)` | PK (UUID) | Unique run ID (also used as LangGraph `thread_id`) |
| `repo_url` | `String(512)` | NOT NULL | Validated GitHub repository URL |
| `issue_number` | `Integer` | NOT NULL | Target GitHub issue number |
| `issue_title` | `String(512)` | NULLABLE | Fetched issue title |
| `status` | `String(32)` | NOT NULL, INDEX | `queued`, `running`, `awaiting_approval`, `completed`, `rejected`, `failed`, `cancelled` |
| `root_cause` | `Text` | NULLABLE | Identified root cause |
| `implementation_plan` | `Text` | NULLABLE | Generated implementation plan |
| `diff_patch` | `Text` | NULLABLE | Unified git diff of generated changes |
| `user_id` | `String(36)` | NULLABLE, FK `users.id` ON DELETE SET NULL, INDEX | Owner of the run. `NULL` for runs made without sign-in (local mode, and rows older than migration `0003`); in sign-in mode a run without an owner is visible to nobody |
| `test_command` | `String(256)` | NOT NULL | Test command executed in sandbox |
| `sandbox_image` | `String(256)` | NULLABLE | Image the run's tests and install use; `NULL` means the built-in image (added in migration `0002`) |
| `setup_command` | `String(256)` | NULLABLE | Dependency install command run once before the tests; `NULL` means no install phase (migration `0002`) |
| `test_passed` | `Boolean` | NULLABLE | Result of latest sandbox test run |
| `test_output` | `Text` | NULLABLE | Truncated stdout/stderr from latest test run |
| `retry_count` | `Integer` | NOT NULL, DEFAULT 0 | Current test-fix retry count |
| `max_retries` | `Integer` | NOT NULL, DEFAULT 3 | Maximum allowed retries |
| `branch_name` | `String(256)` | NULLABLE | Created feature branch name |
| `pr_url` | `String(512)` | NULLABLE | Created GitHub Pull Request URL |
| `error_message` | `Text` | NULLABLE | Terminal error description if `failed` |
| `created_at` | `DateTime(tz)` | NOT NULL | UTC creation timestamp |
| `updated_at` | `DateTime(tz)` | NOT NULL | UTC last-updated timestamp |

### `run_events`
Append-only audit log of graph node transitions and key actions.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `Integer` | PK, Auto-increment | Event sequence ID |
| `run_id` | `String(36)` | FK -> `solve_runs.id`, INDEX | Parent run ID |
| `node_name` | `String(64)` | NOT NULL | LangGraph node name |
| `event_type` | `String(32)` | NOT NULL | `started`, `completed`, `failed`, `interrupted`, `resumed`, `cancelled` |
| `message` | `Text` | NOT NULL | Human-readable summary |
| `created_at` | `DateTime(tz)` | NOT NULL | UTC timestamp |

### `human_approvals`
Records explicit human-in-the-loop decisions before PR creation.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `Integer` | PK, Auto-increment | Approval record ID |
| `run_id` | `String(36)` | FK -> `solve_runs.id`, INDEX | Parent run ID |
| `approved` | `Boolean` | NOT NULL | `true` = proceed to PR, `false` = reject |
| `reviewer` | `String(128)` | NOT NULL | Reviewer identifier |
| `comment` | `Text` | NULLABLE | Optional review feedback |
| `created_at` | `DateTime(tz)` | NOT NULL | UTC timestamp |

---

### `users`
A person who signed in with GitHub (`AUTH_MODE=github`). Added in migration `0003`.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `String(36)` | PRIMARY KEY | UUID4 |
| `github_id` | `BigInteger` | NOT NULL, UNIQUE | GitHub's numeric account id. Accounts are matched on this, never on the login, which can be renamed or reused |
| `login` | `String(64)` | NOT NULL, INDEX | GitHub username, refreshed at every sign-in |
| `name` | `String(256)` | NULLABLE | Display name |
| `avatar_url` | `String(512)` | NULLABLE | An https address only |
| `github_token_encrypted` | `Text` | NOT NULL | The user's GitHub access token, encrypted with Fernet. Never stored or logged in clear |
| `created_at` | `DateTime(tz)` | NOT NULL | First sign-in |
| `last_login_at` | `DateTime(tz)` | NOT NULL | Latest sign-in |

### `sessions`
A signed-in browser.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `String(64)` | PRIMARY KEY | SHA-256 (hex) of the cookie value. The cookie value itself is never stored |
| `user_id` | `String(36)` | NOT NULL, FK `users.id` ON DELETE CASCADE, INDEX | Who is signed in |
| `created_at` | `DateTime(tz)` | NOT NULL | When the session started |
| `expires_at` | `DateTime(tz)` | NOT NULL, INDEX | Absolute expiry (`SESSION_TTL_HOURS`). Expired rows are removed when met and at every sign-in |

---

## 3. LangGraph Checkpointer Configuration

- **Development (Default):** `SqliteSaver` connected to `data/checkpoints.db` (`check_same_thread=False`).
- **Production:** `PostgresSaver` connected via `DATABASE_URL` with `checkpointer.setup()` run at application startup.
- **Thread ID Mapping:** Always pass `config={"configurable": {"thread_id": run_id}}` to `graph.invoke(...)` and `graph.invoke(Command(resume=...), config=config)`.
