import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import * as client from "../api/client";
import { ApiError } from "../api/client";
import type { RunEvent } from "../api/types";
import { makeDetail, makeEvent } from "../test/fixtures";
import { RunPage } from "./RunPage";

// A fresh spy per test: resetting one shared spy leaked a rejected promise into the next test.
let getRun: MockInstance<typeof client.getRun>;
let getEvents: MockInstance<typeof client.getEvents>;
let cancelRun: MockInstance<typeof client.cancelRun>;
let decideRun: MockInstance<typeof client.decideRun>;

beforeEach(() => {
  getRun = vi.spyOn(client, "getRun");
  getEvents = vi.spyOn(client, "getEvents");
  cancelRun = vi.spyOn(client, "cancelRun");
  decideRun = vi.spyOn(client, "decideRun");
  window.localStorage.clear();
  getEvents.mockResolvedValue({ run_id: "r1", events: [] });
});

afterEach(() => {
  getRun.mockRestore();
  getEvents.mockRestore();
  cancelRun.mockRestore();
});

function renderRun() {
  return render(
    <MemoryRouter initialEntries={["/runs/r1"]}>
      <Routes>
        <Route path="/runs/:runId" element={<RunPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

function withEvents(events: RunEvent[]) {
  getEvents.mockResolvedValue({ run_id: "r1", events });
}

const progress = () => screen.findByRole("list", { name: "Agent progress" });

describe("RunPage: header", () => {
  it("shows a loading note first", async () => {
    let answer: (run: ReturnType<typeof makeDetail>) => void = () => {};
    getRun.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    renderRun();
    expect(screen.getByText("Loading run…")).toBeInTheDocument();
    answer(makeDetail());
    expect(await screen.findByRole("heading", { name: /Fix off-by-one/ })).toBeInTheDocument();
  });

  it("shows the title, repository, status and the attempt number", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "running", retry_count: 1, max_retries: 3 }));
    renderRun();
    expect(await screen.findByRole("heading", { name: "Fix off-by-one error in pagination" })).toBeInTheDocument();
    expect(screen.getByText("Running")).toBeInTheDocument();
    expect(screen.getByText(/octocat\/hello · issue #42 · attempt 2 of 4/)).toBeInTheDocument();
  });

  it("falls back to the issue number when the title is not known yet", async () => {
    getRun.mockResolvedValue(makeDetail({ issue_title: null, issue_number: 9 }));
    renderRun();
    expect(await screen.findByRole("heading", { name: "Issue #9" })).toBeInTheDocument();
  });

  it("links to the pull request safely", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "completed", pr_url: "https://github.com/octocat/hello/pull/9" }));
    renderRun();
    const link = await screen.findByRole("link", { name: /View Pull Request on GitHub/ });
    expect(link).toHaveAttribute("href", "https://github.com/octocat/hello/pull/9");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
  });

  it("shows a missing run in plain words, without a pointless retry button", async () => {
    getRun.mockImplementation(() => Promise.reject(new ApiError("not_found", "Run not found: r1", 404)));
    renderRun();
    expect(await screen.findByRole("alert")).toHaveTextContent("Run not found: r1");
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
  });

  it("offers to try again after a network error", async () => {
    const user = userEvent.setup();
    getRun
      .mockImplementationOnce(() => Promise.reject(new ApiError("network", "Cannot reach the API.")))
      .mockResolvedValue(makeDetail({ status: "completed" }));
    renderRun();
    expect(await screen.findByRole("alert")).toHaveTextContent("Cannot reach the API.");
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: /Fix off-by-one/ })).toBeInTheDocument();
  });
});

describe("RunPage: what the agent is doing", () => {
  it("shows the finished steps, the current one, and what is still to come", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "running" }));
    withEvents([
      makeEvent({ id: 1, node_name: "fetch_issue", event_type: "started" }),
      makeEvent({ id: 2, node_name: "fetch_issue", event_type: "completed", message: "Fetched issue #42 with 0 comments" }),
      makeEvent({ id: 3, node_name: "explore_repo", event_type: "started" }),
    ]);
    renderRun();

    const list = await progress();
    const states = within(list).getAllByRole("listitem").map((li) => li.getAttribute("data-state"));
    expect(states.slice(0, 3)).toEqual(["done", "running", "pending"]);
    expect(within(list).getByText("Fetched issue #42 with 0 comments")).toBeInTheDocument();
    expect(screen.getByText("Now:").parentElement).toHaveTextContent("Now: Exploring the repository");
  });

  it("shows every step as pending for a run that has not started", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "queued" }));
    renderRun();

    const list = await progress();
    const states = new Set(within(list).getAllByRole("listitem").map((li) => li.getAttribute("data-state")));
    expect([...states]).toEqual(["pending"]);
    expect(screen.queryByText("Now:")).not.toBeInTheDocument();
  });

  it("includes the install step only for a run that has a setup command", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "queued", setup_command: "npm install" }));
    renderRun();
    expect(await screen.findByText("Install dependencies")).toBeInTheDocument();
  });

  it("explains a retry: the failed test run, the analysis and the second attempt", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "running", retry_count: 1, max_retries: 3 }));
    withEvents([
      makeEvent({ id: 1, node_name: "run_tests_in_sandbox", event_type: "started" }),
      makeEvent({ id: 2, node_name: "run_tests_in_sandbox", event_type: "completed", message: "Tests failed (exit code 1) in 3.5s" }),
      makeEvent({ id: 3, node_name: "analyze_test_failure", event_type: "completed", message: "Analyzed test failure; retry 1 of 3" }),
      makeEvent({ id: 4, node_name: "generate_and_apply_patch", event_type: "started" }),
    ]);
    renderRun();

    expect(await screen.findByText("Tests did not pass")).toBeInTheDocument();
    expect(screen.getByText("Tests failed (exit code 1) in 3.5s")).toBeInTheDocument();
    expect(screen.getByText("Now:").parentElement).toHaveTextContent("Writing a patch");
  });

  it("shows the agent's reasoning as formatted cards once it exists", async () => {
    getRun.mockResolvedValue(
      makeDetail({
        status: "awaiting_approval",
        root_cause: "The slice bound drops the **last** item.",
        implementation_plan: "1. Remove the `- 1`\n2. Run the tests",
      }),
    );
    renderRun();
    expect(await screen.findByRole("region", { name: "Root cause" })).toBeInTheDocument();
    expect(screen.getByText("last").tagName).toBe("STRONG");
    expect(screen.getByRole("region", { name: "Implementation plan" })).toBeInTheDocument();
    expect(screen.getAllByRole("listitem").some((li) => li.textContent?.startsWith("Remove the"))).toBe(true);
  });

  it("says the agent has not worked out the diagnosis yet while it is working", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "running" }));
    renderRun();
    expect((await screen.findAllByText(/has not worked this out yet/)).length).toBe(2);
  });

  it("shows no reasoning cards for a failed run that never got that far", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "failed", error_message: "fetch_issue failed: HTTP 404" }));
    renderRun();
    await screen.findByRole("heading", { name: /Fix off-by-one/ });
    expect(screen.queryByRole("region", { name: "Root cause" })).not.toBeInTheDocument();
  });

  it("shows the proposed change as a diff and the test result as a panel", async () => {
    getRun.mockResolvedValue(
      makeDetail({
        status: "awaiting_approval",
        diff_patch: "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-old\n+new\n",
        test_passed: true,
        test_output: "3 passed in 0.1s",
      }),
    );
    renderRun();
    expect(await screen.findByRole("region", { name: "Proposed change" })).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "Changes in x.py" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Test results" })).toBeInTheDocument();
    expect(screen.getByText("Tests passed")).toBeInTheDocument();
  });

  it("shows no diff or test panel for a run that has produced neither", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "running" }));
    renderRun();
    await screen.findByRole("heading", { name: /Fix off-by-one/ });
    expect(screen.queryByRole("region", { name: "Proposed change" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Test results" })).not.toBeInTheDocument();
  });
});

describe("RunPage: how a run ended", () => {
  it("tells the user a run is waiting for them", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "awaiting_approval" }));
    withEvents([makeEvent({ id: 1, node_name: "await_human_approval", event_type: "interrupted", message: "Tests passed; waiting for human approval" })]);
    renderRun();
    expect(await screen.findByText(/The tests passed and the agent is waiting for you/)).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Your decision" })).toBeInTheDocument();
    expect(screen.getByText("Now:").parentElement).toHaveTextContent("Waiting for your approval");
  });

  it("explains why a run failed, with a suggestion for a failure it recognises", async () => {
    getRun.mockResolvedValue(
      makeDetail({
        status: "failed",
        error_message: "fetch_issue failed: GitHub request failed for o/r#9 (HTTP 404)",
      }),
    );
    withEvents([
      makeEvent({ id: 1, node_name: "fetch_issue", event_type: "started" }),
      makeEvent({ id: 2, node_name: "fetch_issue", event_type: "failed", message: "fetch_issue failed: GitHub request failed for o/r#9 (HTTP 404)" }),
    ]);
    renderRun();

    expect(await screen.findByRole("alert")).toHaveTextContent("HTTP 404");
    expect(screen.getByText(/could not find that issue/i)).toBeInTheDocument();
    const list = await progress();
    expect(within(list).getAllByRole("listitem")[0]).toHaveAttribute("data-state", "failed");
    expect(screen.queryByText("Now:")).not.toBeInTheDocument();
  });

  it("shows the failure without a suggestion when it has none", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "failed", error_message: "Unexpected error: KeyError" }));
    renderRun();
    expect(await screen.findByRole("alert")).toHaveTextContent("Unexpected error: KeyError");
    expect(screen.getAllByRole("paragraph")).toBeDefined();
    expect(screen.queryByText(/Check the repository/)).not.toBeInTheDocument();
  });

  it("says a cancelled run pushed nothing", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "cancelled", error_message: "Run was cancelled" }));
    renderRun();
    expect(await screen.findByText(/This run was cancelled\. Nothing was pushed/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("does not show a spinner or a 'Now' line for a step that was open when the run was cancelled", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "cancelled", error_message: "Run was cancelled" }));
    withEvents([
      makeEvent({ id: 1, node_name: "explore_repo", event_type: "started" }),
      makeEvent({ id: 2, node_name: "api", event_type: "cancelled", message: "Run cancelled by request" }),
    ]);
    const { container } = renderRun();

    const list = await progress();
    expect(within(list).getAllByRole("listitem").map((li) => li.getAttribute("data-state"))).toEqual([
      "cancelled",
      "cancelled",
    ]);
    expect(screen.queryByText("Now:")).not.toBeInTheDocument();
    expect(container.querySelector(".animate-spin")).toBeNull();
  });

  it("says a rejected run pushed nothing", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "rejected" }));
    renderRun();
    expect(await screen.findByText(/You rejected this change\. Nothing was pushed/)).toBeInTheDocument();
  });

  it("shows nothing extra for a run that opened its pull request", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "completed", pr_url: "https://github.com/o/r/pull/1" }));
    renderRun();
    await screen.findByRole("link", { name: /View Pull Request/ });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByText(/The tests passed and the agent is waiting for you/)).not.toBeInTheDocument();
  });
});

describe("RunPage: cancelling", () => {
  it.each(["queued", "running"])("offers to cancel a %s run", async (status) => {
    getRun.mockResolvedValue(makeDetail({ status }));
    renderRun();
    expect(await screen.findByRole("button", { name: "Cancel run" })).toBeInTheDocument();
  });

  it.each(["awaiting_approval", "completed", "failed", "rejected", "cancelled"])(
    "does not offer to cancel a %s run",
    async (status) => {
      getRun.mockResolvedValue(makeDetail({ status }));
      renderRun();
      await screen.findByRole("heading", { name: /Fix off-by-one/ });
      expect(screen.queryByRole("button", { name: "Cancel run" })).not.toBeInTheDocument();
    },
  );

  it("cancels, then looks at the run again and shows it as cancelled", async () => {
    const user = userEvent.setup();
    getRun.mockResolvedValueOnce(makeDetail({ run_id: "r1", status: "running" }));
    getRun.mockResolvedValue(makeDetail({ run_id: "r1", status: "cancelled", error_message: "Run was cancelled" }));
    cancelRun.mockResolvedValue({ run_id: "r1", status: "cancelled" });
    renderRun();

    await user.click(await screen.findByRole("button", { name: "Cancel run" }));
    await user.click(screen.getByRole("button", { name: "Yes, cancel" }));

    await waitFor(() => expect(cancelRun).toHaveBeenCalledExactlyOnceWith("r1"));
    expect(await screen.findByText(/This run was cancelled/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel run" })).not.toBeInTheDocument();
  });
});

describe("RunPage: deciding", () => {
  const WAITING = {
    status: "awaiting_approval",
    run_id: "r1",
    diff_patch: "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-old\n+new\n",
    test_passed: true,
    test_output: "3 passed in 0.1s",
  };

  it("shows the decision box only to a run that is waiting for one", async () => {
    getRun.mockResolvedValue(makeDetail(WAITING));
    renderRun();
    expect(await screen.findByRole("region", { name: "Your decision" })).toBeInTheDocument();
  });

  it.each(["queued", "running", "completed", "failed", "rejected", "cancelled"])(
    "does not show the decision box for a %s run",
    async (status) => {
      getRun.mockResolvedValue(makeDetail({ status }));
      renderRun();
      await screen.findByRole("heading", { name: /Fix off-by-one/ });
      expect(screen.queryByRole("region", { name: "Your decision" })).not.toBeInTheDocument();
    },
  );

  it("puts the decision box after the diff and the tests, so they are reviewed first", async () => {
    getRun.mockResolvedValue(makeDetail(WAITING));
    renderRun();
    const decision = await screen.findByRole("region", { name: "Your decision" });
    const diff = screen.getByRole("region", { name: "Proposed change" });
    const tests = screen.getByRole("region", { name: "Test results" });
    expect(diff.compareDocumentPosition(decision) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(tests.compareDocumentPosition(decision) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("approves, then shows the pull request that was opened", async () => {
    const user = userEvent.setup();
    getRun.mockResolvedValueOnce(makeDetail(WAITING));
    getRun.mockResolvedValue(
      makeDetail({
        status: "completed",
        run_id: "r1",
        branch_name: "fix/issue-42-r1",
        pr_url: "https://github.com/octocat/hello/pull/9",
      }),
    );
    decideRun.mockResolvedValue({
      run_id: "r1",
      status: "completed",
      branch_name: "fix/issue-42-r1",
      pr_url: "https://github.com/octocat/hello/pull/9",
      error_message: null,
    });
    renderRun();

    await user.type(await screen.findByLabelText("Your name"), "alice");
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    await user.click(screen.getByRole("button", { name: "Yes, approve and open the PR" }));

    await waitFor(() => expect(decideRun).toHaveBeenCalledExactlyOnceWith("r1", { approved: true, reviewer: "alice" }));
    const link = await screen.findByRole("link", { name: /View Pull Request on GitHub/ });
    expect(link).toHaveAttribute("href", "https://github.com/octocat/hello/pull/9");
    expect(screen.getByText("The pull request is open.")).toBeInTheDocument();
    expect(screen.getByText("fix/issue-42-r1")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Your decision" })).not.toBeInTheDocument();
  });

  it("rejects, then shows that nothing was pushed", async () => {
    const user = userEvent.setup();
    getRun.mockResolvedValueOnce(makeDetail(WAITING));
    getRun.mockResolvedValue(makeDetail({ status: "rejected", run_id: "r1" }));
    decideRun.mockResolvedValue({ run_id: "r1", status: "rejected", branch_name: null, pr_url: null, error_message: null });
    renderRun();

    await user.type(await screen.findByLabelText("Your name"), "bob");
    await user.click(screen.getByRole("button", { name: "Reject" }));
    await user.click(screen.getByRole("button", { name: "Yes, reject it" }));

    expect(await screen.findByText(/You rejected this change\. Nothing was pushed/)).toBeInTheDocument();
    expect(decideRun).toHaveBeenCalledExactlyOnceWith("r1", { approved: false, reviewer: "bob" });
  });

  it("shows why the pull request could not be opened, and that the branch is already on GitHub", async () => {
    const user = userEvent.setup();
    getRun.mockResolvedValueOnce(makeDetail(WAITING));
    getRun.mockResolvedValue(
      makeDetail({
        status: "failed",
        run_id: "r1",
        branch_name: "fix/issue-42-r1",
        error_message: "create_pr failed: GitHub request failed (HTTP 403)",
      }),
    );
    decideRun.mockResolvedValue({
      run_id: "r1",
      status: "failed",
      branch_name: "fix/issue-42-r1",
      pr_url: null,
      error_message: "create_pr failed: GitHub request failed (HTTP 403)",
    });
    renderRun();

    await user.type(await screen.findByLabelText("Your name"), "alice");
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    await user.click(screen.getByRole("button", { name: "Yes, approve and open the PR" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("HTTP 403");
    expect(screen.getByText(/was already pushed to GitHub/)).toHaveTextContent("fix/issue-42-r1");
    expect(screen.queryByRole("link", { name: /View Pull Request/ })).not.toBeInTheDocument();
  });

  it("shows the real state when somebody else decided first (409)", async () => {
    const user = userEvent.setup();
    getRun.mockResolvedValueOnce(makeDetail(WAITING));
    getRun.mockResolvedValue(makeDetail({ status: "rejected", run_id: "r1" }));
    decideRun.mockImplementation(() =>
      Promise.reject(new ApiError("conflict", "Run is 'rejected', not awaiting approval", 409)),
    );
    renderRun();

    await user.type(await screen.findByLabelText("Your name"), "alice");
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    await user.click(screen.getByRole("button", { name: "Yes, approve and open the PR" }));

    expect(await screen.findByText(/You rejected this change/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Your decision" })).not.toBeInTheDocument();
  });
});

describe("RunPage: the finished pull request", () => {
  it("shows the pull request prominently with the branch, and a reminder that the agent never merges", async () => {
    getRun.mockResolvedValue(
      makeDetail({
        status: "completed",
        branch_name: "fix/issue-42-abcd1234",
        pr_url: "https://github.com/octocat/hello/pull/9",
      }),
    );
    renderRun();
    expect(await screen.findByText("The pull request is open.")).toBeInTheDocument();
    expect(screen.getByText("fix/issue-42-abcd1234")).toBeInTheDocument();
    expect(screen.getByText(/the agent never merges/)).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /View Pull Request/ })).toHaveLength(1);
  });
});