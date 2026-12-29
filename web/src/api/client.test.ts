import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  apiBaseUrl,
  cancelRun,
  createRun,
  decideRun,
  getEvents,
  getMe,
  getRun,
  listRuns,
  loginUrl,
  onUnauthorized,
  signOut,
} from "./client";

function respond(status: number, body: unknown): Response {
  return new Response(typeof body === "string" ? body : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

async function failure(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise;
  } catch (error) {
    expect(error).toBeInstanceOf(ApiError);
    return error as ApiError;
  }
  throw new Error("expected the call to fail");
}

describe("apiBaseUrl", () => {
  it("defaults to the local API", () => {
    vi.stubEnv("VITE_API_BASE_URL", "");
    expect(apiBaseUrl()).toBe("http://localhost:8000");
  });

  it("uses the configured address and drops trailing slashes", () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://agent.example.com//");
    expect(apiBaseUrl()).toBe("https://agent.example.com");
  });
});

describe("requests", () => {
  it("lists runs with a limit and offset", async () => {
    fetchMock.mockResolvedValue(respond(200, { items: [], total: 0 }));
    await listRuns({ limit: 10, offset: 20 });
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe("http://localhost:8000/api/v1/runs?limit=10&offset=20");
  });

  it("posts the run as JSON", async () => {
    fetchMock.mockResolvedValue(respond(202, { run_id: "r1", status: "queued" }));
    const created = await createRun({ repo_url: "https://github.com/a/b", issue_number: 3 });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://localhost:8000/api/v1/runs");
    expect(init.method).toBe("POST");
    expect(new Headers(init.headers).get("Content-Type")).toBe("application/json");
    expect(JSON.parse(init.body as string)).toEqual({ repo_url: "https://github.com/a/b", issue_number: 3 });
    expect(created.run_id).toBe("r1");
  });

  it("encodes the run id in the address", async () => {
    fetchMock.mockResolvedValue(respond(200, {}));
    await getRun("a/b c");
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain("/api/v1/runs/a%2Fb%20c");
  });

  it("reads the event log of a run", async () => {
    fetchMock.mockResolvedValue(respond(200, { run_id: "r1", events: [{ id: 1 }] }));
    const log = await getEvents("r1");
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe("http://localhost:8000/api/v1/runs/r1/events");
    expect(log.events).toHaveLength(1);
  });

  it("cancels a run with a POST and no body", async () => {
    fetchMock.mockResolvedValue(respond(200, { run_id: "r1", status: "cancelled" }));
    const result = await cancelRun("r/1");
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://localhost:8000/api/v1/runs/r%2F1/cancel");
    expect(init.method).toBe("POST");
    expect(init.body).toBeUndefined();
    expect(result.status).toBe("cancelled");
  });

  it("reports a refused cancel in the server's words", async () => {
    fetchMock.mockResolvedValue(
      respond(409, { detail: "Run is awaiting approval; reject it with approved=false instead" }),
    );
    const error = await failure(cancelRun("r1"));
    expect(error.kind).toBe("conflict");
    expect(error.message).toContain("reject it");
  });
});

describe("errors", () => {
  it("reports a server that cannot be reached", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    const error = await failure(listRuns());
    expect(error.kind).toBe("network");
    expect(error.message).toContain("http://localhost:8000");
  });

  it("lets an aborted request through untouched (not an API failure)", async () => {
    fetchMock.mockRejectedValue(new DOMException("aborted", "AbortError"));
    await expect(listRuns()).rejects.toMatchObject({ name: "AbortError" });
  });

  it("maps validation errors to the form fields and strips pydantic's prefix", async () => {
    fetchMock.mockResolvedValue(
      respond(422, {
        detail: [
          { loc: ["body", "repo_url"], msg: "Value error, Invalid repository URL" },
          { loc: ["body", "issue_number"], msg: "Input should be greater than 0" },
        ],
      }),
    );
    const error = await failure(createRun({ repo_url: "x", issue_number: 0 }));
    expect(error.kind).toBe("validation");
    expect(error.status).toBe(422);
    expect(error.fieldErrors).toEqual({
      repo_url: "Invalid repository URL",
      issue_number: "Input should be greater than 0",
    });
    expect(error.message).toContain("repo_url: Invalid repository URL");
  });

  it("keeps the first message when a field has several", async () => {
    fetchMock.mockResolvedValue(
      respond(422, { detail: [{ loc: ["body", "x"], msg: "first" }, { loc: ["body", "x"], msg: "second" }] }),
    );
    expect((await failure(listRuns())).fieldErrors).toEqual({ x: "first" });
  });

  it("shows the server's sentence for a plain-text 422 (for example setup is disabled)", async () => {
    fetchMock.mockResolvedValue(respond(422, { detail: "setup_command is disabled on this server." }));
    const error = await failure(createRun({ repo_url: "x", issue_number: 1 }));
    expect(error.message).toBe("setup_command is disabled on this server.");
    expect(error.fieldErrors).toEqual({});
  });

  it("survives a 422 with an empty or odd detail", async () => {
    fetchMock.mockResolvedValue(respond(422, { detail: [] }));
    expect((await failure(listRuns())).message).toMatch(/rejected the request/);
    fetchMock.mockResolvedValue(respond(422, {}));
    expect((await failure(listRuns())).kind).toBe("validation");
  });

  it("maps 404 and 409 to their own kinds with the server's words", async () => {
    fetchMock.mockResolvedValue(respond(404, { detail: "Run not found: x" }));
    const missing = await failure(getRun("x"));
    expect([missing.kind, missing.message]).toEqual(["not_found", "Run not found: x"]);

    fetchMock.mockResolvedValue(respond(409, { detail: "Run is 'completed'" }));
    const conflict = await failure(getRun("x"));
    expect([conflict.kind, conflict.status]).toEqual(["conflict", 409]);
  });

  it("gives a calm message for a 500 that is not JSON", async () => {
    fetchMock.mockResolvedValue(new Response("<html>Internal Server Error</html>", { status: 500 }));
    const error = await failure(listRuns());
    expect(error.kind).toBe("server");
    expect(error.message).toContain("500");
    expect(error.message).not.toContain("<html>");
  });
});

describe("decideRun", () => {
  const result = {
    run_id: "r1",
    status: "completed",
    branch_name: "fix/issue-42-r1",
    pr_url: "https://github.com/o/r/pull/9",
    error_message: null,
  };

  it("posts the decision as JSON to the approve address of that run", async () => {
    fetchMock.mockResolvedValue(respond(200, result));
    const answer = await decideRun("r/1", { approved: true, reviewer: "alice", comment: "ok" });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://localhost:8000/api/v1/runs/r%2F1/approve");
    expect(init.method).toBe("POST");
    expect(new Headers(init.headers).get("Content-Type")).toBe("application/json");
    expect(JSON.parse(init.body as string)).toEqual({ approved: true, reviewer: "alice", comment: "ok" });
    expect(answer.pr_url).toBe("https://github.com/o/r/pull/9");
  });

  it("sends a rejection as a real boolean false", async () => {
    fetchMock.mockResolvedValue(respond(200, { ...result, status: "rejected", pr_url: null }));
    await decideRun("r1", { approved: false, reviewer: "bob" });
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(JSON.parse(init.body as string)).toEqual({ approved: false, reviewer: "bob" });
  });

  it("returns a failed outcome as an answer, not an error (the decision itself was accepted)", async () => {
    fetchMock.mockResolvedValue(respond(200, { ...result, status: "failed", error_message: "create_pr failed" }));
    const answer = await decideRun("r1", { approved: true, reviewer: "alice" });
    expect(answer.status).toBe("failed");
    expect(answer.error_message).toBe("create_pr failed");
  });

  it("reports a run that was already decided as a conflict", async () => {
    fetchMock.mockResolvedValue(respond(409, { detail: "Run is 'completed', not awaiting approval" }));
    const error = await failure(decideRun("r1", { approved: true, reviewer: "alice" }));
    expect([error.kind, error.status]).toEqual(["conflict", 409]);
    expect(error.message).toContain("not awaiting approval");
  });

  it("maps a refused name to the reviewer field", async () => {
    fetchMock.mockResolvedValue(
      respond(422, { detail: [{ loc: ["body", "reviewer"], msg: "String should have at least 1 character" }] }),
    );
    const error = await failure(decideRun("r1", { approved: true, reviewer: "" }));
    expect(error.fieldErrors).toEqual({ reviewer: "String should have at least 1 character" });
  });

  it("reports a lost connection as a network error", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    expect((await failure(decideRun("r1", { approved: true, reviewer: "alice" }))).kind).toBe("network");
  });
});

describe("sign-in support", () => {
  it("sends the session cookie with every request", async () => {
    fetchMock.mockResolvedValue(respond(200, { items: [], total: 0 }));
    await listRuns();
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init.credentials).toBe("include");
  });

  it("sends it on a request that changes data too, and keeps the other options", async () => {
    fetchMock.mockResolvedValue(respond(200, { run_id: "r1", status: "cancelled" }));
    await cancelRun("r1");
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init.credentials).toBe("include");
    expect(init.method).toBe("POST");
  });

  it("reads who is signed in from /auth/me", async () => {
    const me = { mode: "github", authenticated: true, user: { login: "octocat", name: null, avatar_url: null } };
    fetchMock.mockResolvedValue(respond(200, me));
    await expect(getMe()).resolves.toEqual(me);
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe("http://localhost:8000/auth/me");
  });

  it("signs out with a POST to /auth/logout", async () => {
    fetchMock.mockResolvedValue(respond(200, { signed_out: true }));
    await expect(signOut()).resolves.toEqual({ signed_out: true });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://localhost:8000/auth/logout");
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("include");
  });

  it("points the sign-in link at the API, which redirects to GitHub", () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://agent.example.com/");
    expect(loginUrl()).toBe("https://agent.example.com/auth/login");
  });

  it("calls a 401 'unauthorized' and says so in plain words", async () => {
    fetchMock.mockResolvedValue(respond(401, { detail: "Not signed in" }));
    const error = await failure(listRuns());
    expect(error.kind).toBe("unauthorized");
    expect(error.status).toBe(401);
    expect(error.message).toMatch(/not signed in/i);
  });

  it("tells every listener about a 401, and stops once one has unsubscribed", async () => {
    fetchMock.mockResolvedValue(respond(401, { detail: "Not signed in" }));
    const first = vi.fn();
    const second = vi.fn();
    const stopFirst = onUnauthorized(first);
    const stopSecond = onUnauthorized(second);

    await failure(listRuns());
    expect(first).toHaveBeenCalledTimes(1);
    expect(second).toHaveBeenCalledTimes(1);

    stopFirst();
    await failure(listRuns());
    expect(first).toHaveBeenCalledTimes(1);
    expect(second).toHaveBeenCalledTimes(2);
    stopSecond();
  });

  it("does not call listeners for other failures", async () => {
    const listener = vi.fn();
    const stop = onUnauthorized(listener);
    for (const status of [403, 404, 409, 500]) {
      fetchMock.mockResolvedValueOnce(respond(status, { detail: "no" }));
      await failure(listRuns());
    }
    stop();
    expect(listener).not.toHaveBeenCalled();
  });

  it("keeps the server's wording for a refused cross-site request (403)", async () => {
    fetchMock.mockResolvedValue(respond(403, { detail: "This request did not come from the web app." }));
    const error = await failure(cancelRun("r1"));
    expect(error.kind).toBe("server");
    expect(error.status).toBe(403);
    expect(error.message).toBe("This request did not come from the web app.");
  });
});

function respondWith(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

describe("limits set by the server", () => {
  it("calls a 429 'rate_limited' and keeps the server's explanation", async () => {
    fetchMock.mockResolvedValue(
      respondWith(429, { detail: "You already have 2 runs in progress, which is the limit (2)." }),
    );
    const error = await failure(createRun({ repo_url: "https://github.com/o/r", issue_number: 1 }));
    expect(error.kind).toBe("rate_limited");
    expect(error.status).toBe(429);
    expect(error.message).toBe("You already have 2 runs in progress, which is the limit (2).");
  });

  it("reads how long to wait from Retry-After", async () => {
    fetchMock.mockResolvedValue(respondWith(429, { detail: "Slow down." }, { "Retry-After": "37" }));
    const error = await failure(listRuns());
    expect(error.retryAfterSeconds).toBe(37);
  });

  it.each([[""], ["soon"], ["-5"], ["1.5"], ["Wed, 21 Oct 2026 07:28:00 GMT"], ["99999999"]])(
    "does not trust a Retry-After of %j",
    async (value) => {
      fetchMock.mockResolvedValue(respondWith(429, { detail: "Slow down." }, { "Retry-After": value }));
      const error = await failure(listRuns());
      expect(error.retryAfterSeconds).toBeNull();
    },
  );

  it("has no wait to report when the server gave none", async () => {
    fetchMock.mockResolvedValue(respondWith(429, { detail: "Busy." }));
    expect((await failure(listRuns())).retryAfterSeconds).toBeNull();
  });

  it("says something useful when a 429 comes without an explanation", async () => {
    fetchMock.mockResolvedValue(new Response("", { status: 429 }));
    const error = await failure(listRuns());
    expect(error.kind).toBe("rate_limited");
    expect(error.message).toMatch(/too many requests/i);
  });

  it("calls a 413 'too_large'", async () => {
    fetchMock.mockResolvedValue(respondWith(413, { detail: "The request is too large. The limit is 65536 bytes." }));
    const error = await failure(createRun({ repo_url: "https://github.com/o/r", issue_number: 1 }));
    expect(error.kind).toBe("too_large");
    expect(error.message).toContain("too large");
  });

  it("does not treat a 429 as a sign-out", async () => {
    const listener = vi.fn();
    const stop = onUnauthorized(listener);
    fetchMock.mockResolvedValue(respondWith(429, { detail: "Slow down." }));
    await failure(listRuns());
    stop();
    expect(listener).not.toHaveBeenCalled();
  });
});
