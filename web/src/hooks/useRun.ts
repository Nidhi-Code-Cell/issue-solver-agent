import { useEffect, useState } from "react";
import { ApiError, getRun } from "../api/client";
import type { RunDetail } from "../api/types";
import { isFinal } from "../lib/status";

export const RUN_REFRESH_MS = 3_000;

export interface RunState {
  run: RunDetail | null;
  loading: boolean;
  error: ApiError | null;
}

/** One run's full record, refreshed until it reaches a final status. */
export function useRun(runId: string): RunState {
  // The state remembers which run it belongs to, so moving to another run starts from "loading"
  // without resetting state inside the effect.
  const [held, setHeld] = useState<RunState & { forId: string }>({
    forId: runId,
    run: null,
    loading: true,
    error: null,
  });

  useEffect(() => {
    const controller = new AbortController();
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const load = async (): Promise<void> => {
      let again = true;
      if (!document.hidden) {
        try {
          const run = await getRun(runId, controller.signal);
          if (stopped) return;
          setHeld({ forId: runId, run, loading: false, error: null });
          again = !isFinal(run.status);
        } catch (caught) {
          if (stopped) return;
          const error = caught instanceof ApiError ? caught : new ApiError("network", "Unexpected error.");
          setHeld((current) =>
            current.forId === runId
              ? { ...current, loading: false, error }
              : { forId: runId, run: null, loading: false, error },
          );
          again = error.kind !== "not_found"; // a missing run will not appear by waiting
        }
      }
      if (again && !stopped) timer = setTimeout(() => void load(), RUN_REFRESH_MS);
    };

    void load();
    return () => {
      stopped = true;
      controller.abort();
      clearTimeout(timer);
    };
  }, [runId]);

  return held.forId === runId
    ? { run: held.run, loading: held.loading, error: held.error }
    : { run: null, loading: true, error: null };
}
