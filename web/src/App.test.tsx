import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { RunDetail, RunEvent, RunSummary } from "./api/types";
import { LOCAL_ME, jsonResponse, makeDetail, makeEvent, makeSummary } from "./test/fixtures";

interface Backend {
  runs: RunSummary[];
  details: Record<string, RunDetail>;
  events: Record<string, RunEvent[]>;
  created: unknown[];
}

let backend: Backend;
let fetchMock: ReturnType<typeof vi.fn>;

function install(): void {
  fetchMock = vi.fn(async (input: string, init?: RequestInit) => {
    const url = new URL(input);
    if (url.pathname === "/auth/me") return jsonResponse(200, LOCAL_ME);
    if (url.pathname === "/api/v1/runs" && init?.method === "POST") {
      backend.created.push(JSON.parse(init.body as string));
      const created = makeDetail({ run_id: "new-run", status: "queued" });
      backend.details["new-run"] = created;
      backend.runs = [makeSummary({ run_id: "new-run", status: "queued" }), ...backend.runs];
      return jsonResponse(202, { run_id: "new-run", status: "queued" });
    }
    if (url.pathname === "/api/v1/runs") {
      return jsonResponse(200, { items: backend.runs, total: backend.runs.length });
    }
    const events = /^\/api\/v1\/runs\/([^/]+)\/events$/.exec(url.pathname);
    if (events) {
      const id = decodeURIComponent(events[1] ?? "");
      return backend.details[id]
        ? jsonResponse(200, { run_id: id, events: backend.events[id] ?? [] })
        : jsonResponse(404, { detail: "Run not found" });
    }
    const cancel = /^\/api\/v1\/runs\/([^/]+)\/cancel$/.exec(url.pathname);
    if (cancel && init?.method === "POST") {
      const id = decodeURIComponent(cancel[1] ?? "");
      const run = backend.details[id];
      if (!run) return jsonResponse(404, { detail: "Run not found" });
      backend.details[id] = { ...run, status: "cancelled", error_message: "Run was cancelled" };
      return jsonResponse(200, { run_id: id, status: "cancelled" });
    }
    const match = /^\/api\/v1\/runs\/([^/]+)$/.exec(url.pathname);
    const detail = match ? backend.details[decodeURIComponent(match[1] ?? "")] : undefined;
    return detail ? jsonResponse(200, detail) : jsonResponse(404, { detail: "Run not found" });
  });
  vi.stubGlobal("fetch", fetchMock);
}

beforeEach(() => {
  backend = { runs: [], details: {}, events: {}, created: [] };
  install();
});

afterEach(() => vi.unstubAllGlobals());

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

describe("the whole home screen", () => {
  it("shows the submit form, and the history once it has loaded", async () => {
    backend.runs = [
      makeSummary({ run_id: "a", status: "awaiting_approval", issue_title: "Fix pagination" }),
      makeSummary({ run_id: "b", status: "completed", issue_title: "Fix login", pr_url: "https://github.com/o/r/pull/1" }),
      makeSummary({ run_id: "c", status: "failed", issue_title: "Fix parser" }),
    ];
    renderAt("/");
    expect(await screen.findByRole("heading", { name: "Solve a GitHub issue" })).toBeInTheDocument();
    const history = await screen.findByRole("region", { name: "Run history" });
    expect(await within(history).findByText("Fix pagination")).toBeInTheDocument();
    expect(within(history).getByText("Needs approval")).toBeInTheDocument();
    expect(within(history).getByText("PR opened")).toBeInTheDocument();
    expect(within(history).getByText("Failed")).toBeInTheDocument();
  });

  it("starts a run and takes the user to its page", async () => {
    const user = userEvent.setup();
    renderAt("/");
    await user.type(await screen.findByLabelText("GitHub repository"), "octocat/hello");
    await user.type(screen.getByLabelText("Issue #"), "42");
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));

    expect(await screen.findByRole("link", { name: "← All runs" })).toBeInTheDocument();
    expect(await screen.findByText("Fix off-by-one error in pagination")).toBeInTheDocument();
    expect(backend.created).toEqual([{ repo_url: "https://github.com/octocat/hello", issue_number: 42 }]);
  });

  it("goes back to the list from a run page", async () => {
    const user = userEvent.setup();
    backend.details["x"] = makeDetail({ run_id: "x", status: "completed" });
    renderAt("/runs/x");
    await user.click(await screen.findByRole("link", { name: "← All runs" }));
    expect(await screen.findByRole("heading", { name: "Solve a GitHub issue" })).toBeInTheDocument();
  });

  it("opens a run from the history", async () => {
    const user = userEvent.setup();
    backend.runs = [makeSummary({ run_id: "x", issue_title: "Fix pagination", status: "completed" })];
    backend.details["x"] = makeDetail({ run_id: "x", issue_title: "Fix pagination", status: "completed" });
    renderAt("/");
    await user.click(await screen.findByRole("link", { name: /Fix pagination/ }));
    expect(await screen.findByRole("heading", { name: "Fix pagination" })).toBeInTheDocument();
  });

  it("tells the user when the API cannot be reached", async () => {
    // Sign-in is checked first and answers; the run list is what cannot be reached.
    fetchMock.mockImplementation(async (input: string) =>
      new URL(input).pathname === "/auth/me"
        ? jsonResponse(200, LOCAL_ME)
        : Promise.reject(new TypeError("Failed to fetch")),
    );
    renderAt("/");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Cannot reach the Issue Solver API");
    await waitFor(() => expect(screen.queryByText("Loading runs…")).not.toBeInTheDocument());
  });

  it("follows a run from start to cancel through the real client", async () => {
    const user = userEvent.setup();
    backend.details["w"] = makeDetail({ run_id: "w", status: "running" });
    backend.events["w"] = [
      makeEvent({ id: 1, node_name: "fetch_issue", event_type: "started" }),
      makeEvent({ id: 2, node_name: "fetch_issue", event_type: "completed", message: "Fetched issue #42 with 0 comments" }),
      makeEvent({ id: 3, node_name: "explore_repo", event_type: "started" }),
    ];
    renderAt("/runs/w");

    expect(await screen.findByText("Fetched issue #42 with 0 comments")).toBeInTheDocument();
    expect(screen.getByText("Now:").parentElement).toHaveTextContent("Exploring the repository");

    await user.click(screen.getByRole("button", { name: "Cancel run" }));
    await user.click(screen.getByRole("button", { name: "Yes, cancel" }));

    expect(await screen.findByText(/This run was cancelled/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel run" })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url, init]) => String(url).endsWith("/runs/w/cancel") && init?.method === "POST")).toBe(true);
  });
  it("explains an unknown page", async () => {
    renderAt("/nowhere");
    expect(await screen.findByText(/That page does not exist/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to all runs" })).toHaveAttribute("href", "/");
  });
});
