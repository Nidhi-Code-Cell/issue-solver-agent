import { useCallback, useEffect, useState } from "react";
import { ApiError, getEvents, getRun } from "../api/client";
import type { RunDetail, RunEvent } from "../api/types";
import { isFinal } from "../lib/status";

export const RUN_REFRESH_MS = 3_000;
/**
 * The server saves a final status a moment before it logs the last event, so one more look is
 * taken shortly after the status turns final. Without it the timeline could miss its last line.
 */
export const SETTLE_MS = 1_500;

export interface RunState {
  run: RunDetail | null;
  /** The run's audit log, oldest first. */
  events: RunEvent[];
  loading: boolean;
  error: ApiError | null;
  /** Look again right now, for example after the user cancelled the run. */
  refresh: () => void;
}

interface Held {
  forId: string;
  run: RunDetail | null;
  events: RunEvent[];
  loading: boolean;
  error: ApiError | null;
}

/** One run's record and event log, refreshed until the run reaches a final status. */
export function useRun(runId: string): RunState {
  // The state remembers which run it belongs to, so moving to another run starts from "loading"
  // without resetting state inside the effect.
  const [held, setHeld] = useState<Held>({ forId: runId, run: null, events: [], loading: true, error: null });
  const [ticket, setTicket] = useState(0);
  const refresh = useCallback(() => setTicket((n) => n + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    let stopped = false;
    let settled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const load = async (): Promise<void> => {
      let wait: number | null = RUN_REFRESH_MS;
      if (!document.hidden) {
        try {
          // Run first, then events: the log is then at least as new as the status.
          const run = await getRun(runId, controller.signal);
          const log = await getEvents(runId, controller.signal);
          if (stopped) return;
          setHeld({ forId: runId, run, events: log.events, loading: false, error: null });
          if (isFinal(run.status)) {
            wait = settled ? null : SETTLE_MS;
            settled = true;
          } else {
            settled = false;
          }
        } catch (caught) {
          if (stopped) return;
          const error = caught instanceof ApiError ? caught : new ApiError("network", "Unexpected error.");
          setHeld((current) =>
            current.forId === runId
              ? { ...current, loading: false, error }
              : { forId: runId, run: null, events: [], loading: false, error },
          );
          if (error.kind === "not_found") wait = null; // a missing run will not appear by waiting
        }
      }
      if (wait !== null && !stopped) timer = setTimeout(() => void load(), wait);
    };

    void load();
    return () => {
      stopped = true;
      controller.abort();
      clearTimeout(timer);
    };
  }, [runId, ticket]);

  return held.forId === runId
    ? { run: held.run, events: held.events, loading: held.loading, error: held.error, refresh }
    : { run: null, events: [], loading: true, error: null, refresh };
}
