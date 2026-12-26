import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, listRuns } from "../api/client";
import type { RunSummary } from "../api/types";
import { isWorking } from "../lib/status";

export const BUSY_REFRESH_MS = 4_000;
export const IDLE_REFRESH_MS = 15_000;

export interface RunsState {
  runs: RunSummary[];
  total: number;
  /** True only until the first answer arrives. */
  loading: boolean;
  error: ApiError | null;
  refresh: () => void;
}

/** The run history, refreshed by itself: quickly while a run is working, slowly otherwise. */
export function useRuns(): RunsState {
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);
  const [ticket, setTicket] = useState(0);
  const refresh = useCallback(() => setTicket((n) => n + 1), []);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => {
    const controller = new AbortController();
    let stopped = false;

    const load = async (): Promise<void> => {
      let next = IDLE_REFRESH_MS;
      // A hidden tab does not need fresh data; it catches up when the tab is shown again.
      if (!document.hidden) {
        try {
          const data = await listRuns({ signal: controller.signal });
          if (stopped) return;
          setRuns(data.items);
          setTotal(data.total);
          setError(null);
          if (data.items.some((run) => isWorking(run.status))) next = BUSY_REFRESH_MS;
        } catch (caught) {
          if (stopped) return;
          setError(caught instanceof ApiError ? caught : new ApiError("network", "Unexpected error."));
        } finally {
          if (!stopped) setLoading(false);
        }
      }
      if (!stopped) timer.current = setTimeout(() => void load(), next);
    };

    void load();
    return () => {
      stopped = true;
      controller.abort();
      clearTimeout(timer.current);
    };
  }, [ticket]);

  return { runs, total, loading, error, refresh };
}
