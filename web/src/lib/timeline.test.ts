import { describe, expect, it } from "vitest";
import type { RunEvent } from "../api/types";
import { buildTimeline, currentStep, type TimelineStep } from "./timeline";

/** Builds an event log. Each call adds `gap` seconds to the clock, like a real run. */
function log() {
  const events: RunEvent[] = [];
  let clock = Date.parse("2026-12-26T10:00:00Z");
  const add = (node: string, type: string, message?: string, gap = 2): void => {
    clock += gap * 1000;
    events.push({
      id: events.length + 1,
      node_name: node,
      event_type: type,
      message: message ?? `${node} ${type}`,
      created_at: new Date(clock).toISOString(),
    });
  };
  return { events, add };
}

const PLAIN = { status: "running", setup_command: null };

function summary(steps: TimelineStep[]): string[] {
  return steps.map((s) => `${s.node}:${s.state}`);
}

function untilPatched(add: ReturnType<typeof log>["add"]) {
  add("fetch_issue", "started");
  add("fetch_issue", "completed", "Fetched issue #42 with 0 comments");
  add("explore_repo", "started");
  add("explore_repo", "completed", "Cloned repository (4 files); 2 likely file(s)");
  add("diagnose_and_plan", "started");
  add("diagnose_and_plan", "completed", "Diagnosed root cause; plan covers 2 file(s)");
  add("generate_and_apply_patch", "started");
  add("generate_and_apply_patch", "completed", "Patch applied to 1 file(s) (attempt 1)");
}

describe("a run that has not produced any event yet", () => {
  it("lists every step as pending (without install when there is no setup command)", () => {
    const steps = buildTimeline([], { status: "queued", setup_command: null });
    expect(summary(steps)).toEqual([
      "fetch_issue:pending",
      "explore_repo:pending",
      "diagnose_and_plan:pending",
      "generate_and_apply_patch:pending",
      "run_tests_in_sandbox:pending",
      "await_human_approval:pending",
      "create_pr:pending",
    ]);
    expect(steps[0]?.label).toBe("Fetch the issue");
  });

  it("includes the install step when the run has a setup command", () => {
    const steps = buildTimeline([], { status: "queued", setup_command: "npm install" });
    expect(steps.map((s) => s.node)).toContain("setup_sandbox");
    expect(steps.map((s) => s.node).indexOf("setup_sandbox")).toBe(3);
  });
});

describe("a run that is working", () => {
  it("shows finished steps, the running one and what is still to come", () => {
    const { events, add } = log();
    add("fetch_issue", "started");
    add("fetch_issue", "completed", "Fetched issue #42 with 0 comments", 3);
    add("explore_repo", "started");

    const steps = buildTimeline(events, PLAIN);

    expect(summary(steps)).toEqual([
      "fetch_issue:done",
      "explore_repo:running",
      "diagnose_and_plan:pending",
      "generate_and_apply_patch:pending",
      "run_tests_in_sandbox:pending",
      "await_human_approval:pending",
      "create_pr:pending",
    ]);
    expect(steps[0]).toMatchObject({
      label: "Fetched the issue",
      detail: "Fetched issue #42 with 0 comments",
      seconds: 3,
    });
    expect(steps[1]).toMatchObject({ label: "Exploring the repository", detail: "", seconds: null });
  });

  it("does not show the boring 'x started' message as a detail", () => {
    const { events, add } = log();
    add("fetch_issue", "started");
    expect(buildTimeline(events, PLAIN)[0]?.detail).toBe("");
  });

  it("puts the install step between planning and patching when there is one", () => {
    const { events, add } = log();
    add("fetch_issue", "started");
    add("fetch_issue", "completed");
    add("explore_repo", "started");
    add("explore_repo", "completed");
    add("diagnose_and_plan", "started");
    add("diagnose_and_plan", "completed");
    add("setup_sandbox", "started");
    add("setup_sandbox", "completed", "Dependencies installed in 2.5s; 1 new path(s) kept out of the diff");
    add("generate_and_apply_patch", "started");

    const steps = buildTimeline(events, { status: "running", setup_command: "npm install" });

    expect(summary(steps).slice(2, 6)).toEqual([
      "diagnose_and_plan:done",
      "setup_sandbox:done",
      "generate_and_apply_patch:running",
      "run_tests_in_sandbox:pending",
    ]);
    expect(steps[3]?.label).toBe("Installed dependencies");
  });

  it("treats a patch that retries inside itself as one step with the newest detail", () => {
    const { events, add } = log();
    add("generate_and_apply_patch", "started");
    add("generate_and_apply_patch", "started", "Retrying patch (attempt 2/3): search text not found");

    const steps = buildTimeline(events, PLAIN).filter((s) => s.node === "generate_and_apply_patch");

    expect(steps).toHaveLength(1);
    expect(steps[0]).toMatchObject({
      state: "running",
      detail: "Retrying patch (attempt 2/3): search text not found",
    });
  });

  it("ignores events of a kind it does not know", () => {
    const { events, add } = log();
    add("fetch_issue", "started");
    add("fetch_issue", "heartbeat");
    add("fetch_issue", "completed");

    expect(summary(buildTimeline(events, PLAIN))[0]).toBe("fetch_issue:done");
  });

  it("names a step it does not know in plain words", () => {
    const { events, add } = log();
    add("lint_patch", "started");
    add("lint_patch", "completed", "Lint clean");

    const step = buildTimeline(events, PLAIN)[0];

    expect(step).toMatchObject({ node: "lint_patch", state: "done", label: "Lint patch", detail: "Lint clean" });
  });

  it("does not depend on the order the events arrive in", () => {
    const { events, add } = log();
    add("fetch_issue", "started");
    add("fetch_issue", "completed");
    add("explore_repo", "started");

    expect(buildTimeline([...events].reverse(), PLAIN)).toEqual(buildTimeline(events, PLAIN));
  });

  it("gives every step a stable key, so the list does not flicker between refreshes", () => {
    const { events, add } = log();
    add("fetch_issue", "started");
    const before = buildTimeline(events, PLAIN).map((s) => s.key);
    add("fetch_issue", "completed");
    add("explore_repo", "started");
    const after = buildTimeline(events, PLAIN).map((s) => s.key);

    expect(after.slice(0, before.length)).toEqual(before);
    expect(new Set(after).size).toBe(after.length);
  });
});

describe("tests that fail and are retried", () => {
  function retried() {
    const { events, add } = log();
    untilPatched(add);
    add("run_tests_in_sandbox", "started");
    add("run_tests_in_sandbox", "completed", "Tests failed (exit code 1) in 3.5s", 4);
    add("analyze_test_failure", "started");
    add("analyze_test_failure", "completed", "Analyzed test failure; retry 1 of 3");
    add("generate_and_apply_patch", "started");
    add("generate_and_apply_patch", "completed", "Patch applied to 1 file(s) (attempt 1)");
    add("run_tests_in_sandbox", "started");
    add("run_tests_in_sandbox", "completed", "Tests passed (exit code 0) in 2.3s");
    add("await_human_approval", "interrupted", "Tests passed; waiting for human approval");
    return events;
  }

  it("numbers the repeated steps and marks the failed test run as a warning, not a failure", () => {
    const steps = buildTimeline(retried(), { status: "awaiting_approval", setup_command: null });
    const tests = steps.filter((s) => s.node === "run_tests_in_sandbox");

    expect(tests.map((s) => [s.attempt, s.state, s.label])).toEqual([
      [1, "warning", "Tests did not pass"],
      [2, "done", "Ran the tests in the Docker sandbox"],
    ]);
    expect(steps.filter((s) => s.node === "generate_and_apply_patch").map((s) => s.attempt)).toEqual([1, 2]);
    expect(steps.find((s) => s.node === "analyze_test_failure")?.attempt).toBeNull(); // only one
    expect(tests[0]?.detail).toBe("Tests failed (exit code 1) in 3.5s");
  });

  it("does not number steps that happened once", () => {
    const { events, add } = log();
    untilPatched(add);
    const steps = buildTimeline(events, PLAIN);
    expect(steps.every((s) => s.attempt === null)).toBe(true);
  });

  it("shows only the steps after the last one reached as pending", () => {
    const { events, add } = log();
    untilPatched(add);
    add("run_tests_in_sandbox", "started");
    add("run_tests_in_sandbox", "completed", "Tests failed (exit code 1) in 3.5s");
    add("analyze_test_failure", "started");

    const steps = buildTimeline(events, PLAIN);

    expect(summary(steps).slice(-3)).toEqual([
      "analyze_test_failure:running",
      "await_human_approval:pending",
      "create_pr:pending",
    ]);
  });

  it.each([
    "Tests timed out and were killed after 120.0s",
    "Tests were killed for exceeding the memory limit after 3.0s",
  ])("treats '%s' as a test run that did not pass", (message) => {
    const { events, add } = log();
    add("run_tests_in_sandbox", "started");
    add("run_tests_in_sandbox", "completed", message);

    expect(buildTimeline(events, PLAIN)[0]?.state).toBe("warning");
  });

  it("treats a passing test run as done", () => {
    const { events, add } = log();
    add("run_tests_in_sandbox", "started");
    add("run_tests_in_sandbox", "completed", "Tests passed (exit code 0) in 4.0s");

    expect(buildTimeline(events, PLAIN)[0]?.state).toBe("done");
  });
});

describe("waiting for the human", () => {
  it("shows the approval pause as waiting, with the pull request still to come", () => {
    const { events, add } = log();
    untilPatched(add);
    add("run_tests_in_sandbox", "started");
    add("run_tests_in_sandbox", "completed", "Tests passed (exit code 0) in 4.0s");
    add("await_human_approval", "interrupted", "Tests passed; waiting for human approval");

    const steps = buildTimeline(events, { status: "awaiting_approval", setup_command: null });

    expect(summary(steps).slice(-3)).toEqual([
      "run_tests_in_sandbox:done",
      "await_human_approval:waiting",
      "create_pr:pending",
    ]);
    expect(steps.at(-2)).toMatchObject({
      label: "Waiting for your approval",
      detail: "Tests passed; waiting for human approval",
    });
    expect(currentStep(steps)?.node).toBe("await_human_approval");
  });

  it("shows an approved run through to the pull request", () => {
    const { events, add } = log();
    add("await_human_approval", "interrupted", "Tests passed; waiting for human approval");
    add("await_human_approval", "resumed", "Run approved by alice");
    add("create_pr", "started");
    add("create_pr", "completed", "Opened pull request #9");

    const steps = buildTimeline(events, { status: "completed", setup_command: null });

    expect(summary(steps)).toEqual(["await_human_approval:done", "create_pr:done"]);
    expect(steps[0]?.detail).toBe("Run approved by alice");
    expect(steps[1]?.label).toBe("Opened the pull request");
  });

  it("shows a rejection and nothing pending after it", () => {
    const { events, add } = log();
    add("await_human_approval", "interrupted");
    add("await_human_approval", "resumed", "Run rejected by bob");
    add("mark_rejected", "started");
    add("mark_rejected", "completed", "Run rejected by the reviewer; no branch was pushed and no PR was opened");

    const steps = buildTimeline(events, { status: "rejected", setup_command: null });

    expect(summary(steps)).toEqual(["await_human_approval:done", "mark_rejected:done"]);
    expect(steps[1]?.label).toBe("Change rejected, nothing was pushed");
  });
});

describe("runs that end badly", () => {
  it("shows a failed first step and the stop, with nothing left pending", () => {
    const { events, add } = log();
    add("fetch_issue", "started");
    add("fetch_issue", "failed", "fetch_issue failed: GitHub request failed for o/r#9 (HTTP 404)");

    const steps = buildTimeline(events, { status: "failed", setup_command: null });

    expect(summary(steps)).toEqual(["fetch_issue:failed"]);
    expect(steps[0]).toMatchObject({
      label: "Could not fetch the issue",
      detail: "fetch_issue failed: GitHub request failed for o/r#9 (HTTP 404)",
    });
  });

  it("shows the final 'run stopped' line that arrives without a start event", () => {
    const { events, add } = log();
    untilPatched(add);
    add("run_tests_in_sandbox", "started");
    add("run_tests_in_sandbox", "completed", "Tests failed (exit code 1) in 1.0s");
    add("mark_failed", "failed", "Tests still failing after 3 retries (maximum 3)");

    const steps = buildTimeline(events, { status: "failed", setup_command: null });

    expect(summary(steps).slice(-2)).toEqual(["run_tests_in_sandbox:warning", "mark_failed:failed"]);
    expect(steps.at(-1)).toMatchObject({
      label: "Run stopped",
      detail: "Tests still failing after 3 retries (maximum 3)",
    });
  });

  it("shows an install failure", () => {
    const { events, add } = log();
    add("setup_sandbox", "started");
    add("setup_sandbox", "failed", "setup_sandbox failed: dependency install failed (exit code 1): npm ERR! 404");

    const steps = buildTimeline(events, { status: "failed", setup_command: "npm ci" });

    expect(steps[0]).toMatchObject({ state: "failed", label: "Dependency install failed" });
  });

  it("shows a crash recorded by the executor", () => {
    const { events, add } = log();
    add("executor", "failed", "Unexpected error: KeyError");

    expect(buildTimeline(events, { status: "failed", setup_command: null })[0]).toMatchObject({
      state: "failed",
      label: "Run stopped unexpectedly",
    });
  });

  it("shows a cancel, the step it interrupted, and nothing pending", () => {
    const { events, add } = log();
    add("fetch_issue", "started");
    add("fetch_issue", "completed");
    add("explore_repo", "started");
    add("api", "cancelled", "Run cancelled by request");
    add("explore_repo", "cancelled", "explore_repo stopped: the run was cancelled");

    const steps = buildTimeline(events, { status: "cancelled", setup_command: null });

    expect(summary(steps)).toEqual(["fetch_issue:done", "explore_repo:cancelled", "api:cancelled"]);
    expect(steps.find((s) => s.node === "api")?.label).toBe("Cancelled by you");
    expect(steps.find((s) => s.node === "explore_repo")?.label).toBe("Exploring the repository: stopped");
  });

  it("shows a step that was skipped because of a cancel", () => {
    const { events, add } = log();
    add("api", "cancelled", "Run cancelled by request");
    add("diagnose_and_plan", "cancelled", "diagnose_and_plan skipped: the run was cancelled");

    const steps = buildTimeline(events, { status: "cancelled", setup_command: null });

    expect(summary(steps)).toEqual(["api:cancelled", "diagnose_and_plan:cancelled"]);
  });

  it.each(["completed", "failed", "rejected", "cancelled"])("adds no pending steps for a %s run", (status) => {
    const { events, add } = log();
    add("fetch_issue", "started");
    add("fetch_issue", "completed");

    const steps = buildTimeline(events, { status, setup_command: null });

    expect(summary(steps)).toEqual(["fetch_issue:done"]);
  });
});

describe("a step still open when the run has ended", () => {
  function openExplore() {
    const { events, add } = log();
    add("fetch_issue", "started");
    add("fetch_issue", "completed");
    add("explore_repo", "started");
    return events;
  }

  it.each(["cancelled", "failed", "rejected"])(
    "is shown as stopped, not as still running, once the run is %s",
    (status) => {
      const steps = buildTimeline(openExplore(), { status, setup_command: null });
      expect(steps.find((s) => s.node === "explore_repo")).toMatchObject({
        state: "cancelled",
        label: "Exploring the repository: stopped",
      });
      expect(currentStep(steps)).toBeNull();
    },
  );

  it("is shown as done when the run completed (its closing event has not been read yet)", () => {
    const steps = buildTimeline(openExplore(), { status: "completed", setup_command: null });
    expect(steps.find((s) => s.node === "explore_repo")?.state).toBe("done");
  });

  it("is left running while the run itself is still running", () => {
    const steps = buildTimeline(openExplore(), PLAIN);
    expect(steps.find((s) => s.node === "explore_repo")?.state).toBe("running");
  });

  it("also settles an approval pause that is left open on a final run", () => {
    const { events, add } = log();
    add("await_human_approval", "interrupted", "Tests passed; waiting for human approval");
    const steps = buildTimeline(events, { status: "cancelled", setup_command: null });
    expect(steps[0]?.state).toBe("cancelled");
  });
});

describe("durations", () => {
  it("measures how long a finished step took", () => {
    const { events, add } = log();
    add("explore_repo", "started");
    add("explore_repo", "completed", "done", 4.26);

    expect(buildTimeline(events, PLAIN)[0]?.seconds).toBe(4.3);
  });

  it("gives no duration for a step still running or with odd timestamps", () => {
    const { events, add } = log();
    add("explore_repo", "started");
    expect(buildTimeline(events, PLAIN)[0]?.seconds).toBeNull();

    const backwards: RunEvent[] = [
      { id: 1, node_name: "x", event_type: "started", message: "", created_at: "2026-12-26T10:00:10Z" },
      { id: 2, node_name: "x", event_type: "completed", message: "", created_at: "2026-12-26T10:00:00Z" },
    ];
    expect(buildTimeline(backwards, PLAIN)[0]?.seconds).toBeNull();

    const garbage: RunEvent[] = [
      { id: 1, node_name: "x", event_type: "started", message: "", created_at: "not a date" },
      { id: 2, node_name: "x", event_type: "completed", message: "", created_at: "2026-12-26T10:00:00Z" },
    ];
    expect(buildTimeline(garbage, PLAIN)[0]?.seconds).toBeNull();
  });
});

describe("currentStep", () => {
  it("is the step running now, the latest one if several seem to be", () => {
    const { events, add } = log();
    add("fetch_issue", "started");
    add("fetch_issue", "completed");
    add("explore_repo", "started");
    expect(currentStep(buildTimeline(events, PLAIN))?.node).toBe("explore_repo");
  });

  it("is nothing when the run is over or has not started", () => {
    expect(currentStep(buildTimeline([], { status: "queued", setup_command: null }))).toBeNull();
    const { events, add } = log();
    add("fetch_issue", "started");
    add("fetch_issue", "failed", "boom");
    expect(currentStep(buildTimeline(events, { status: "failed", setup_command: null }))).toBeNull();
  });
});
