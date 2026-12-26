import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { StepState, TimelineStep } from "../lib/timeline";
import { Timeline } from "./Timeline";

function step(overrides: Partial<TimelineStep> = {}): TimelineStep {
  return {
    key: "fetch_issue-1",
    node: "fetch_issue",
    label: "Fetched the issue",
    state: "done",
    detail: "",
    seconds: null,
    attempt: null,
    ...overrides,
  };
}

describe("Timeline", () => {
  it("renders nothing without steps", () => {
    const { container } = render(<Timeline steps={[]} maxAttempts={4} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("lists the steps in order with their detail and duration", () => {
    render(
      <Timeline
        maxAttempts={4}
        steps={[
          step({ detail: "Fetched issue #42 with 0 comments", seconds: 3.2 }),
          step({ key: "explore_repo-1", node: "explore_repo", label: "Exploring the repository", state: "running" }),
        ]}
      />,
    );
    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(within(items[0]!).getByText(/Fetched the issue/)).toBeInTheDocument();
    expect(within(items[0]!).getByText("Fetched issue #42 with 0 comments")).toBeInTheDocument();
    expect(within(items[0]!).getByText("3.2s")).toBeInTheDocument();
    expect(within(items[1]!).getByText(/Exploring the repository/)).toBeInTheDocument();
  });

  it.each<[StepState, string]>([
    ["done", "done"],
    ["running", "in progress"],
    ["waiting", "waiting for you"],
    ["warning", "did not pass"],
    ["failed", "failed"],
    ["cancelled", "stopped"],
    ["pending", "not started"],
  ])("tells a screen reader that a %s step is '%s'", (state, spoken) => {
    render(<Timeline maxAttempts={4} steps={[step({ state })]} />);
    expect(screen.getByRole("listitem")).toHaveAttribute("data-state", state);
    expect(screen.getByText(`(${spoken})`)).toBeInTheDocument();
  });

  it("marks only the step in progress as the current one", () => {
    render(
      <Timeline
        maxAttempts={4}
        steps={[
          step(),
          step({ key: "b", state: "running", label: "Exploring the repository" }),
          step({ key: "c", state: "pending", label: "Diagnose the root cause" }),
        ]}
      />,
    );
    const items = screen.getAllByRole("listitem");
    expect(items.map((li) => li.getAttribute("aria-current"))).toEqual([null, "step", null]);
  });

  it("treats a step waiting for the user as current too", () => {
    render(<Timeline maxAttempts={4} steps={[step({ state: "waiting", label: "Waiting for your approval" })]} />);
    expect(screen.getByRole("listitem")).toHaveAttribute("aria-current", "step");
  });

  it("shows a spinner only for the step that is running", () => {
    const { container } = render(
      <Timeline maxAttempts={4} steps={[step({ state: "done" }), step({ key: "b", state: "running" })]} />,
    );
    expect(container.querySelectorAll(".animate-spin")).toHaveLength(1);
  });

  it("numbers repeated patch and test steps out of the number of attempts", () => {
    render(
      <Timeline
        maxAttempts={4}
        steps={[
          step({ key: "t1", node: "run_tests_in_sandbox", label: "Tests did not pass", state: "warning", attempt: 1 }),
          step({ key: "t2", node: "run_tests_in_sandbox", label: "Ran the tests in the Docker sandbox", attempt: 2 }),
        ]}
      />,
    );
    expect(screen.getByText(/Tests did not pass \(attempt 1 of 4\)/)).toBeInTheDocument();
    expect(screen.getByText(/Ran the tests in the Docker sandbox \(attempt 2 of 4\)/)).toBeInTheDocument();
  });

  it("numbers a repeated analysis step without a total", () => {
    render(
      <Timeline
        maxAttempts={4}
        steps={[step({ node: "analyze_test_failure", label: "Analysed the test failure", attempt: 2 })]}
      />,
    );
    expect(screen.getByText(/Analysed the test failure \(attempt 2\)/)).toBeInTheDocument();
  });

  it("leaves out the total when only one attempt is allowed", () => {
    render(
      <Timeline maxAttempts={1} steps={[step({ node: "generate_and_apply_patch", label: "Wrote a patch", attempt: 1 })]} />,
    );
    expect(screen.getByText(/Wrote a patch \(attempt 1\)/)).toBeInTheDocument();
  });

  it("does not show a duration of zero", () => {
    render(<Timeline maxAttempts={4} steps={[step({ seconds: 0 })]} />);
    expect(screen.queryByText("0s")).not.toBeInTheDocument();
  });
});
