export type Tone = "blue" | "amber" | "green" | "red" | "slate";

export interface StatusView {
  label: string;
  tone: Tone;
  /** Show a spinner: the agent is working right now. */
  busy: boolean;
}

const KNOWN: Record<string, StatusView> = {
  queued: { label: "Queued", tone: "slate", busy: true },
  running: { label: "Running", tone: "blue", busy: true },
  awaiting_approval: { label: "Needs approval", tone: "amber", busy: false },
  completed: { label: "PR opened", tone: "green", busy: false },
  rejected: { label: "Rejected", tone: "slate", busy: false },
  failed: { label: "Failed", tone: "red", busy: false },
  cancelled: { label: "Cancelled", tone: "slate", busy: false },
};

/** How a run status is shown. An unknown status (a newer server) is shown as it is. */
export function statusView(status: string): StatusView {
  return KNOWN[status] ?? { label: status.replace(/_/g, " "), tone: "slate", busy: false };
}

/** True while the agent itself is working (as opposed to waiting for a person or finished). */
export function isWorking(status: string): boolean {
  return status === "queued" || status === "running";
}

/** True once nothing will change on its own any more. */
export function isFinal(status: string): boolean {
  return ["completed", "rejected", "failed", "cancelled"].includes(status);
}
