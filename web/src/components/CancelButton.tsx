import { useRef, useState } from "react";
import { ApiError, cancelRun } from "../api/client";
import { ErrorBanner } from "./ErrorBanner";

interface Props {
  runId: string;
  /** Called after the server answered, whether the cancel worked or the run had already moved on. */
  onDone: () => void;
}

/** Stops a queued or running run, after asking once. */
export function CancelButton({ runId, onDone }: Props) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);

  async function cancel() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError(null);
    try {
      await cancelRun(runId);
      setAsking(false);
      onDone();
    } catch (caught) {
      const failure = caught instanceof ApiError ? caught : new ApiError("server", "Unexpected error.");
      setError(failure.message);
      // 409 means the run finished or changed state meanwhile; show the truth instead of the stale page.
      if (failure.kind === "conflict" || failure.kind === "not_found") {
        setAsking(false);
        onDone();
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2">
      {!asking ? (
        <button
          type="button"
          onClick={() => setAsking(true)}
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          Cancel run
        </button>
      ) : (
        <div role="group" aria-label="Confirm cancel" className="flex flex-wrap items-center gap-2">
          <span className="text-sm text-slate-700">Stop this run? Work done so far is discarded.</span>
          <button
            type="button"
            disabled={busy}
            onClick={() => void cancel()}
            className="rounded-md bg-red-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-red-700 disabled:cursor-not-allowed disabled:bg-red-300"
          >
            {busy ? "Cancelling…" : "Yes, cancel"}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setAsking(false);
              setError(null);
            }}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            Keep running
          </button>
        </div>
      )}
      {error && <ErrorBanner message={error} />}
    </div>
  );
}
