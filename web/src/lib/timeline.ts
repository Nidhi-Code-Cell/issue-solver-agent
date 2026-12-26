import type { RunEvent } from "../api/types";
import { isFinal } from "./status";

export type StepState = "pending" | "running" | "done" | "warning" | "failed" | "waiting" | "cancelled";

export interface TimelineStep {
  /** Stable across refreshes, so the list does not flicker. */
  key: string;
  node: string;
  label: string;
  state: StepState;
  /** The latest message the agent logged for this step. Empty for steps that have not started. */
  detail: string;
  /** How long the step took, once it has ended. */
  seconds: number | null;
  /** 1-based number of this attempt, only for steps that happened more than once. */
  attempt: number | null;
}

export interface TimelineRun {
  status: string;
  setup_command: string | null;
}

interface Wording {
  pending: string;
  running: string;
  done: string;
  failed: string;
}

/** What each graph step is called while it is waiting, running, done and failed. */
const WORDS: Record<string, Wording> = {
  fetch_issue: {
    pending: "Fetch the issue",
    running: "Fetching the issue",
    done: "Fetched the issue",
    failed: "Could not fetch the issue",
  },
  explore_repo: {
    pending: "Explore the repository",
    running: "Exploring the repository",
    done: "Explored the repository",
    failed: "Could not explore the repository",
  },
  diagnose_and_plan: {
    pending: "Diagnose the root cause",
    running: "Diagnosing the root cause",
    done: "Diagnosed the root cause",
    failed: "Could not diagnose the issue",
  },
  setup_sandbox: {
    pending: "Install dependencies",
    running: "Installing dependencies",
    done: "Installed dependencies",
    failed: "Dependency install failed",
  },
  generate_and_apply_patch: {
    pending: "Write a patch",
    running: "Writing a patch",
    done: "Wrote a patch",
    failed: "Could not write a patch",
  },
  run_tests_in_sandbox: {
    pending: "Run the tests in the Docker sandbox",
    running: "Running the tests in the Docker sandbox",
    done: "Ran the tests in the Docker sandbox",
    failed: "The test run could not finish",
  },
  analyze_test_failure: {
    pending: "Analyse a test failure",
    running: "Analysing why the tests failed",
    done: "Analysed the test failure",
    failed: "Could not analyse the test failure",
  },
  await_human_approval: {
    pending: "Wait for your approval",
    running: "Waiting for your approval",
    done: "You made a decision",
    failed: "Approval failed",
  },
  create_pr: {
    pending: "Open the pull request",
    running: "Opening the pull request",
    done: "Opened the pull request",
    failed: "Could not open the pull request",
  },
  mark_rejected: {
    pending: "Record the rejection",
    running: "Recording the rejection",
    done: "Change rejected, nothing was pushed",
    failed: "Could not record the rejection",
  },
  mark_failed: {
    pending: "Stop the run",
    running: "Stopping the run",
    done: "Run stopped",
    failed: "Run stopped",
  },
  executor: {
    pending: "Run the agent",
    running: "Running the agent",
    done: "Agent finished",
    failed: "Run stopped unexpectedly",
  },
  api: {
    pending: "Cancel",
    running: "Cancelling",
    done: "Cancelled",
    failed: "Cancel failed",
  },
};

/** Steps in the order a normal run reaches them. Used to show what is still to come. */
const SPINE = [
  "fetch_issue",
  "explore_repo",
  "diagnose_and_plan",
  "setup_sandbox",
  "generate_and_apply_patch",
  "run_tests_in_sandbox",
  "await_human_approval",
  "create_pr",
] as const;

/** Steps a retry can repeat. Their attempts are numbered when there is more than one. */
const REPEATABLE = new Set(["generate_and_apply_patch", "run_tests_in_sandbox", "analyze_test_failure"]);

const TEST_NOT_PASSED = /^Tests (failed|timed out|were killed)/;

function words(node: string): Wording {
  const known = WORDS[node];
  if (known) return known;
  const name = node.replace(/_/g, " ");
  const title = name.charAt(0).toUpperCase() + name.slice(1);
  return { pending: title, running: `${title}…`, done: title, failed: `${title} failed` };
}

function labelFor(node: string, state: StepState): string {
  const wording = words(node);
  switch (state) {
    case "pending":
      return wording.pending;
    case "running":
      return wording.running;
    case "waiting":
      return wording.running;
    case "failed":
      return wording.failed;
    case "cancelled":
      return node === "api" ? "Cancelled by you" : `${wording.running.replace(/…$/, "")}: stopped`;
    case "warning":
      return "Tests did not pass";
    case "done":
      return wording.done;
  }
}

/** The generic "x started" message tells nothing; anything else (like a patch retry) does. */
function usefulDetail(node: string, message: string): string {
  return message === `${node} started` ? "" : message;
}

function seconds(from: string, to: string): number | null {
  const start = Date.parse(from);
  const end = Date.parse(to);
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return null;
  return Math.round(((end - start) / 1000) * 10) / 10;
}

interface Draft {
  node: string;
  state: StepState;
  detail: string;
  startedAt: string;
  endedAt: string | null;
}

function endState(node: string, type: string, message: string): StepState {
  if (type === "failed") return "failed";
  if (type === "cancelled") return "cancelled";
  if (node === "run_tests_in_sandbox" && TEST_NOT_PASSED.test(message)) return "warning";
  return "done";
}

/**
 * Turn the run's event log into the steps shown to the user.
 *
 * A step is opened by ``started`` (or ``interrupted`` for the approval pause) and closed by
 * ``completed``, ``failed``, ``cancelled`` or ``resumed``. A second ``started`` for a step that is
 * still open is the patch step retrying inside itself, so it only updates the detail. Some events
 * arrive with no opening one (``mark_failed``, the cancel request); they become finished steps.
 * Steps that have not happened yet are added as ``pending`` while the run can still reach them.
 */
export function buildTimeline(events: RunEvent[], run: TimelineRun): TimelineStep[] {
  const drafts: Draft[] = [];
  const open = new Map<string, Draft>();

  for (const event of [...events].sort((a, b) => a.id - b.id)) {
    const { node_name: node, event_type: type, message, created_at: at } = event;
    const current = open.get(node);

    if (type === "started" || type === "interrupted") {
      if (current) {
        const detail = usefulDetail(node, message);
        if (detail) current.detail = detail;
        continue;
      }
      const draft: Draft = {
        node,
        state: type === "interrupted" ? "waiting" : "running",
        detail: type === "interrupted" ? message : usefulDetail(node, message),
        startedAt: at,
        endedAt: null,
      };
      drafts.push(draft);
      open.set(node, draft);
      continue;
    }

    if (type === "completed" || type === "failed" || type === "cancelled" || type === "resumed") {
      const draft: Draft = current ?? { node, state: "done", detail: "", startedAt: at, endedAt: null };
      draft.state = type === "resumed" ? "done" : endState(node, type, message);
      draft.detail = message;
      draft.endedAt = at;
      if (!current) drafts.push(draft);
      open.delete(node);
    }
    // Any other event type is ignored: a newer server may add kinds this page does not know.
  }

  // A run that has ended cannot have a step still in progress. This happens for real: a cancel
  // lands while a step is working, and the step logs its own "stopped" a moment later (or never,
  // if the server was restarted). Show what the run's status says, not a stale spinner.
  if (isFinal(run.status)) {
    for (const draft of open.values()) draft.state = run.status === "completed" ? "done" : "cancelled";
  }

  const total = new Map<string, number>();
  for (const draft of drafts) total.set(draft.node, (total.get(draft.node) ?? 0) + 1);
  const seen = new Map<string, number>();

  const steps: TimelineStep[] = drafts.map((draft) => {
    const count = (seen.get(draft.node) ?? 0) + 1;
    seen.set(draft.node, count);
    const repeated = REPEATABLE.has(draft.node) && (total.get(draft.node) ?? 0) > 1;
    return {
      key: `${draft.node}-${count}`,
      node: draft.node,
      label: labelFor(draft.node, draft.state),
      state: draft.state,
      detail: draft.detail,
      seconds: draft.endedAt ? seconds(draft.startedAt, draft.endedAt) : null,
      attempt: repeated ? count : null,
    };
  });

  if (!isFinal(run.status)) steps.push(...pendingSteps(drafts, run));
  return steps;
}

function pendingSteps(drafts: Draft[], run: TimelineRun): TimelineStep[] {
  const spine = SPINE.filter((node) => node !== "setup_sandbox" || run.setup_command);
  let last = -1;
  for (const draft of drafts) last = Math.max(last, spine.indexOf(draft.node as (typeof SPINE)[number]));
  return spine.slice(last + 1).map((node) => ({
    // The key the step will have once it starts, so it is not rebuilt on the way from pending to running.
    key: `${node}-1`,
    node,
    label: labelFor(node, "pending"),
    state: "pending",
    detail: "",
    seconds: null,
    attempt: null,
  }));
}

/** The step happening right now, if any. */
export function currentStep(steps: TimelineStep[]): TimelineStep | null {
  for (let i = steps.length - 1; i >= 0; i -= 1) {
    const step = steps[i];
    if (step && (step.state === "running" || step.state === "waiting")) return step;
  }
  return null;
}
