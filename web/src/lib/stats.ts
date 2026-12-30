import type { RunSummary } from "../api/types";

export type Outcome = "opened" | "waiting" | "active" | "failed" | "stopped";

const OUTCOME_OF: Record<string, Outcome> = {
  completed: "opened",
  awaiting_approval: "waiting",
  queued: "active",
  running: "active",
  failed: "failed",
};

export interface DayCount {
  key: string;
  label: string;
  count: number;
}

export interface RunStats {
  /** Runs counted (the ones the page has loaded). */
  counted: number;
  byOutcome: Record<Outcome, number>;
  /** Share of finished runs that ended in a pull request, 0 to 100, or null when none has finished. */
  fixRate: number | null;
  /** The last seven days, oldest first, today last. */
  days: DayCount[];
}

export function outcomeOf(status: string): Outcome {
  return OUTCOME_OF[status] ?? "stopped";
}

function dayKey(date: Date): string {
  return `${date.getFullYear()}-${date.getMonth() + 1}-${date.getDate()}`;
}

/** Numbers for the overview on the home page, worked out from the runs already on screen. */
export function computeStats(runs: RunSummary[], now: Date = new Date()): RunStats {
  const byOutcome: Record<Outcome, number> = { opened: 0, waiting: 0, active: 0, failed: 0, stopped: 0 };
  for (const run of runs) byOutcome[outcomeOf(run.status)] += 1;

  const days: DayCount[] = [];
  for (let back = 6; back >= 0; back -= 1) {
    const day = new Date(now.getFullYear(), now.getMonth(), now.getDate() - back);
    days.push({ key: dayKey(day), label: day.toLocaleDateString("en-US", { weekday: "short" }), count: 0 });
  }
  const slot = new Map(days.map((day) => [day.key, day]));
  for (const run of runs) {
    const created = new Date(run.created_at);
    if (Number.isNaN(created.getTime())) continue;
    const day = slot.get(dayKey(created));
    if (day) day.count += 1;
  }

  const rejected = runs.filter((run) => run.status === "rejected").length;
  const finished = byOutcome.opened + byOutcome.failed + rejected;
  return {
    counted: runs.length,
    byOutcome,
    fixRate: finished === 0 ? null : Math.round((byOutcome.opened / finished) * 100),
    days,
  };
}
