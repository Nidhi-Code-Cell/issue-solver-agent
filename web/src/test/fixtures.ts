import type { Me, RunDetail, RunEvent, RunSummary } from "../api/types";

/** What ``GET /auth/me`` says on a server without sign-in. */
export const LOCAL_ME: Me = { mode: "local", authenticated: true, user: null };

/** A server that needs sign-in, and a browser that has none. */
export const SIGNED_OUT_ME: Me = { mode: "github", authenticated: false, user: null };

/** A server that needs sign-in, and a browser that has a session. */
export function signedInMe(login = "octocat", overrides: Partial<Me["user"] & object> = {}): Me {
  return {
    mode: "github",
    authenticated: true,
    user: {
      login,
      name: "The Octocat",
      avatar_url: "https://avatars.githubusercontent.com/u/583231?v=4",
      ...overrides,
    },
  };
}

export function makeSummary(overrides: Partial<RunSummary> = {}): RunSummary {
  return {
    run_id: "11111111-1111-1111-1111-111111111111",
    repo_url: "https://github.com/octocat/hello",
    issue_number: 42,
    issue_title: "Fix off-by-one error in pagination",
    status: "running",
    retry_count: 0,
    pr_url: null,
    created_at: "2026-12-26T10:00:00Z",
    updated_at: "2026-12-26T10:05:00Z",
    ...overrides,
  };
}

export function makeDetail(overrides: Partial<RunDetail> = {}): RunDetail {
  return {
    run_id: "11111111-1111-1111-1111-111111111111",
    repo_url: "https://github.com/octocat/hello",
    issue_number: 42,
    issue_title: "Fix off-by-one error in pagination",
    status: "running",
    root_cause: null,
    implementation_plan: null,
    diff_patch: null,
    test_passed: null,
    test_output: null,
    sandbox_image: null,
    setup_command: null,
    retry_count: 0,
    max_retries: 3,
    branch_name: null,
    pr_url: null,
    error_message: null,
    created_at: "2026-12-26T10:00:00Z",
    updated_at: "2026-12-26T10:05:00Z",
    ...overrides,
  };
}

/** A JSON Response for mocking ``fetch``. */
export function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** A run event with sensible defaults. */
export function makeEvent(overrides: Partial<RunEvent> & { id: number }): RunEvent {
  return {
    node_name: "fetch_issue",
    event_type: "started",
    message: "fetch_issue started",
    created_at: "2026-12-26T10:00:00Z",
    ...overrides,
  };
}
