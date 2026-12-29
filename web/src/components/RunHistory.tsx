import { Link } from "react-router-dom";
import type { ApiError } from "../api/client";
import type { RunSummary } from "../api/types";
import { statusView, type Tone } from "../lib/status";
import { shortRepo } from "../lib/validation";
import { timeAgo } from "../lib/time";
import { ErrorBanner } from "./ErrorBanner";
import { Icon } from "./Icon";
import { StatusPill } from "./StatusPill";

interface Props {
  runs: RunSummary[];
  total: number;
  loading: boolean;
  error: ApiError | null;
  onRetry: () => void;
}

// A coloured edge on each card, so the state of a run can be seen at a glance down the list.
const EDGE: Record<Tone, string> = {
  blue: "border-l-blue-400",
  amber: "border-l-amber-400",
  green: "border-l-green-500",
  red: "border-l-red-400",
  slate: "border-l-slate-300",
};

function Row({ run }: { run: RunSummary }) {
  const title = run.issue_title ?? `Issue #${run.issue_number}`;
  const tone = statusView(run.status).tone;
  return (
    <li>
      <Link
        to={`/runs/${run.run_id}`}
        className={`group grid grid-cols-[auto_1fr_auto] items-center gap-4 border-l-4 px-4 py-3.5 transition hover:bg-indigo-50/50 focus:bg-indigo-50/50 focus:outline-none focus-visible:ring-4 focus-visible:ring-inset focus-visible:ring-indigo-100 ${EDGE[tone]}`}
      >
        <StatusPill status={run.status} />
        <span className="min-w-0">
          <span className="block truncate text-sm font-medium text-slate-900 group-hover:text-indigo-900">
            {title}
          </span>
          <span className="block truncate text-xs text-slate-500">
            {shortRepo(run.repo_url)} · #{run.issue_number}
            {run.retry_count > 0 && ` · ${run.retry_count} ${run.retry_count === 1 ? "retry" : "retries"}`}
          </span>
        </span>
        <span className="flex items-center gap-3 text-right text-xs text-slate-500">
          <span>
            {timeAgo(run.updated_at)}
            {run.pr_url && <span className="block font-medium text-green-700">PR ↗</span>}
          </span>
          <Icon
            name="arrowRight"
            className="h-4 w-4 text-slate-300 transition group-hover:translate-x-0.5 group-hover:text-indigo-500"
          />
        </span>
      </Link>
    </li>
  );
}

/** Grey bars that shimmer where the first runs will appear, so the page does not look empty or stuck. */
function Placeholders() {
  return (
    <ul aria-hidden="true" className="divide-y divide-slate-100">
      {[0, 1, 2].map((n) => (
        <li key={n} className="grid grid-cols-[auto_1fr_auto] items-center gap-4 px-4 py-4">
          <span className="skeleton h-6 w-24 rounded-full" />
          <span className="space-y-2">
            <span className="skeleton block h-3.5 w-2/3 rounded" />
            <span className="skeleton block h-3 w-1/3 rounded" />
          </span>
          <span className="skeleton h-3 w-12 rounded" />
        </li>
      ))}
    </ul>
  );
}

export function RunHistory({ runs, total, loading, error, onRetry }: Props) {
  const waiting = loading && runs.length === 0 && !error;
  return (
    <section
      aria-label="Run history"
      className="animate-fade-up overflow-hidden rounded-2xl border border-slate-200/80 bg-white shadow-card"
    >
      <header className="flex items-baseline justify-between border-b border-slate-100 px-5 py-4">
        <h2 className="text-base font-semibold tracking-tight text-slate-900">Your runs</h2>
        {total > 0 && (
          <span className="text-xs text-slate-500">
            {runs.length < total ? `Showing ${runs.length} of ${total}` : `${total} total`}
          </span>
        )}
      </header>

      {error && (
        <div className="p-4">
          <ErrorBanner
            message={runs.length > 0 ? `${error.message} Showing the last data received.` : error.message}
            onRetry={onRetry}
          />
        </div>
      )}

      {waiting && (
        <>
          <p className="sr-only">Loading runs…</p>
          <Placeholders />
        </>
      )}

      {!loading && !error && runs.length === 0 && (
        <div className="flex flex-col items-center px-6 py-10 text-center">
          <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-indigo-50 text-indigo-500 ring-1 ring-inset ring-indigo-100">
            <Icon name="inbox" className="h-7 w-7" />
          </span>
          <p className="mt-4 text-sm font-medium text-slate-800">Nothing here yet</p>
          <p className="mt-1 max-w-sm text-sm text-slate-500">
            No runs yet. Enter a repository and issue number above to start one.
          </p>
        </div>
      )}

      {runs.length > 0 && (
        <ul className="divide-y divide-slate-100">
          {runs.map((run) => (
            <Row key={run.run_id} run={run} />
          ))}
        </ul>
      )}
    </section>
  );
}
