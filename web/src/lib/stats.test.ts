import { describe, expect, it } from "vitest";
import type { RunSummary } from "../api/types";
import { computeStats, outcomeOf } from "./stats";

const NOW = new Date(2026, 11, 18, 12, 0, 0); // Fri 18 Dec 2026, local time

function run(status: string, createdAt: Date): RunSummary {
  return {
    run_id: `${status}-${createdAt.getTime()}`,
    repo_url: "https://github.com/octocat/hello",
    issue_number: 1,
    issue_title: null,
    status,
    retry_count: 0,
    pr_url: null,
    created_at: createdAt.toISOString(),
    updated_at: createdAt.toISOString(),
  };
}

describe("outcomeOf", () => {
  it.each([
    ["completed", "opened"],
    ["awaiting_approval", "waiting"],
    ["queued", "active"],
    ["running", "active"],
    ["failed", "failed"],
    ["rejected", "stopped"],
    ["cancelled", "stopped"],
    ["something_new", "stopped"],
  ])("puts %s under %s", (status, outcome) => {
    expect(outcomeOf(status)).toBe(outcome);
  });
});

describe("computeStats", () => {
  it("counts each outcome", () => {
    const stats = computeStats(
      [run("completed", NOW), run("completed", NOW), run("failed", NOW), run("awaiting_approval", NOW)],
      NOW,
    );
    expect(stats.counted).toBe(4);
    expect(stats.byOutcome).toEqual({ opened: 2, waiting: 1, active: 0, failed: 1, stopped: 0 });
  });

  it("works out the fix rate from finished runs only", () => {
    const stats = computeStats(
      [run("completed", NOW), run("failed", NOW), run("rejected", NOW), run("running", NOW), run("awaiting_approval", NOW)],
      NOW,
    );
    expect(stats.fixRate).toBe(33); // 1 of the 3 finished runs
  });

  it("has no fix rate until something has finished", () => {
    expect(computeStats([run("running", NOW)], NOW).fixRate).toBeNull();
    expect(computeStats([], NOW).fixRate).toBeNull();
  });

  it("gives seven days, oldest first and today last, and counts runs into them", () => {
    const yesterday = new Date(2026, 11, 17, 9, 0, 0);
    const longAgo = new Date(2026, 10, 1, 9, 0, 0);
    const stats = computeStats([run("completed", NOW), run("failed", yesterday), run("failed", longAgo)], NOW);
    expect(stats.days).toHaveLength(7);
    expect(stats.days.map((day) => day.label)).toEqual(["Sat", "Sun", "Mon", "Tue", "Wed", "Thu", "Fri"]);
    expect(stats.days.map((day) => day.count)).toEqual([0, 0, 0, 0, 0, 1, 1]);
  });

  it("ignores a run whose date cannot be read", () => {
    const broken = { ...run("completed", NOW), created_at: "not a date" };
    expect(computeStats([broken], NOW).days.every((day) => day.count === 0)).toBe(true);
  });
});
