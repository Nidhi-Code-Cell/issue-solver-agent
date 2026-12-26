import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import { makeSummary } from "../test/fixtures";
import { RunHistory } from "./RunHistory";

function renderHistory(props: Partial<React.ComponentProps<typeof RunHistory>> = {}) {
  return render(
    <MemoryRouter>
      <RunHistory runs={[]} total={0} loading={false} error={null} onRetry={vi.fn()} {...props} />
    </MemoryRouter>,
  );
}

describe("RunHistory", () => {
  it("shows a loading note before the first answer", () => {
    renderHistory({ loading: true });
    expect(screen.getByText("Loading runs…")).toBeInTheDocument();
  });

  it("invites the user to start a run when there are none", () => {
    renderHistory();
    expect(screen.getByText(/No runs yet/)).toBeInTheDocument();
  });

  it("lists each run with title, repository, issue and status", () => {
    renderHistory({
      total: 2,
      runs: [
        makeSummary({ run_id: "a", status: "awaiting_approval" }),
        makeSummary({ run_id: "b", issue_title: null, issue_number: 7, status: "failed", retry_count: 2 }),
      ],
    });
    const rows = screen.getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(within(rows[0]!).getByText("Fix off-by-one error in pagination")).toBeInTheDocument();
    expect(within(rows[0]!).getByText(/octocat\/hello · #42/)).toBeInTheDocument();
    expect(within(rows[0]!).getByText("Needs approval")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("Issue #7")).toBeInTheDocument(); // no title yet
    expect(within(rows[1]!).getByText(/2 retries/)).toBeInTheDocument();
    expect(within(rows[1]!).getByText("Failed")).toBeInTheDocument();
  });

  it("says 'retry' for a single retry and shows nothing for none", () => {
    renderHistory({ total: 2, runs: [makeSummary({ run_id: "a", retry_count: 1 }), makeSummary({ run_id: "b" })] });
    expect(screen.getByText(/1 retry/)).toBeInTheDocument();
    expect(screen.getAllByText(/retr/)).toHaveLength(1);
  });

  it("links every row to its run page", () => {
    renderHistory({ total: 1, runs: [makeSummary({ run_id: "run-77" })] });
    expect(screen.getByRole("link")).toHaveAttribute("href", "/runs/run-77");
  });

  it("marks a run that has a pull request", () => {
    renderHistory({
      total: 1,
      runs: [makeSummary({ status: "completed", pr_url: "https://github.com/octocat/hello/pull/9" })],
    });
    expect(screen.getByText("PR opened")).toBeInTheDocument();
    expect(screen.getByText("PR ↗")).toBeInTheDocument();
  });

  it("shows how many runs are listed out of the total", () => {
    renderHistory({ total: 120, runs: [makeSummary()] });
    expect(screen.getByText("Showing 1 of 120")).toBeInTheDocument();
  });

  it("says 'total' when everything is shown", () => {
    renderHistory({ total: 1, runs: [makeSummary()] });
    expect(screen.getByText("1 total")).toBeInTheDocument();
  });

  it("explains an error and offers a retry when there is nothing to show", async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();
    renderHistory({ error: new ApiError("network", "Cannot reach the API."), onRetry });
    expect(screen.getByRole("alert")).toHaveTextContent("Cannot reach the API.");
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(onRetry).toHaveBeenCalledOnce();
    expect(screen.queryByText(/No runs yet/)).not.toBeInTheDocument();
  });

  it("keeps showing the last data when a refresh fails, and says so", () => {
    renderHistory({ total: 1, runs: [makeSummary()], error: new ApiError("network", "Cannot reach the API.") });
    expect(screen.getByRole("alert")).toHaveTextContent("Showing the last data received");
    expect(screen.getByText("Fix off-by-one error in pagination")).toBeInTheDocument();
  });
});
