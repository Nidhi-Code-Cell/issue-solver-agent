import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import * as client from "../api/client";
import { ApiError } from "../api/client";
import { makeDetail } from "../test/fixtures";
import { RunPage } from "./RunPage";

// A fresh spy per test: resetting one shared spy leaked a rejected promise into the next test.
let getRun: MockInstance<typeof client.getRun>;

beforeEach(() => {
  getRun = vi.spyOn(client, "getRun");
});

afterEach(() => getRun.mockRestore());

function renderRun() {
  return render(
    <MemoryRouter initialEntries={["/runs/r1"]}>
      <Routes>
        <Route path="/runs/:runId" element={<RunPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("RunPage", () => {
  it("shows a loading note first", async () => {
    let answer: (run: ReturnType<typeof makeDetail>) => void = () => {};
    getRun.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    renderRun();
    expect(screen.getByText("Loading run…")).toBeInTheDocument();
    answer(makeDetail());
    expect(await screen.findByRole("heading")).toBeInTheDocument();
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

  it("shows the agent's findings once they exist", async () => {
    getRun.mockResolvedValue(
      makeDetail({
        status: "awaiting_approval",
        root_cause: "The slice bound drops the last item.",
        implementation_plan: "1. Remove the - 1",
        diff_patch: "--- a/x.py\n+++ b/x.py\n",
        test_output: "3 passed in 0.1s",
      }),
    );
    renderRun();
    expect(await screen.findByText("The slice bound drops the last item.")).toBeInTheDocument();
    expect(screen.getByText("1. Remove the - 1")).toBeInTheDocument();
    expect(screen.getByText(/\+\+\+ b\/x\.py/)).toBeInTheDocument();
    expect(screen.getByText("3 passed in 0.1s")).toBeInTheDocument();
  });

  it("leaves out sections that are still empty", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "running" }));
    renderRun();
    await screen.findByRole("heading");
    for (const title of ["Root cause", "Plan", "Proposed change", "Test output"]) {
      expect(screen.queryByText(title)).not.toBeInTheDocument();
    }
  });

  it("tells the user a run is waiting for them", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "awaiting_approval" }));
    renderRun();
    expect(await screen.findByText(/waiting for you/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "the API page" })).toHaveAttribute("href", "http://127.0.0.1:8000/docs");
  });

  it("does not show that hint for other statuses", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "completed" }));
    renderRun();
    await screen.findByRole("heading");
    expect(screen.queryByText(/waiting for you/)).not.toBeInTheDocument();
  });

  it("links to the pull request safely", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "completed", pr_url: "https://github.com/octocat/hello/pull/9" }));
    renderRun();
    const link = await screen.findByRole("link", { name: /View Pull Request on GitHub/ });
    expect(link).toHaveAttribute("href", "https://github.com/octocat/hello/pull/9");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
  });

  it("shows why a run failed", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "failed", error_message: "fetch_issue failed: HTTP 404" }));
    renderRun();
    expect(await screen.findByRole("alert")).toHaveTextContent("fetch_issue failed: HTTP 404");
    expect(screen.getByText("Failed")).toBeInTheDocument();
  });

  it("shows a missing run in plain words", async () => {
    getRun.mockImplementation(() => Promise.reject(new ApiError("not_found", "Run not found: r1", 404)));
    renderRun();
    expect(await screen.findByRole("alert")).toHaveTextContent("Run not found: r1");
  });
});
