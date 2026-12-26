import { Link } from "react-router-dom";
import type { ApiError } from "../api/client";
import type { RunSummary } from "../api/types";
import { shortRepo } from "../lib/validation";
import { timeAgo } from "../lib/time";
import { ErrorBanner } from "./ErrorBanner";
import { StatusPill } from "./StatusPill";

interface Props {
  runs: RunSummary[];
  total: number;
  loading: boolean;
  error: ApiError | null;
  onRetry: () => void;
}

function Row({ run }: { run: RunSummary }) {
  const title = run.issue_title ?? `Issue #${run.issue_number}`;
  return (
    <li>
      <Link
        to={`/runs/${run.run_id}`}
        className="grid grid-cols-[auto_1fr_auto] items-center gap-4 px-4 py-3 hover:bg-slate-50 focus:bg-slate-50 focus:outline-none"
      >
        <StatusPill status={run.status} />
        <span className="min-w-0">
          <span className="block truncate text-sm font-medium text-slate-900">{title}</span>
          <span className="block truncate text-xs text-slate-500">
            {shortRepo(run.repo_url)} · #{run.issue_number}
            {run.retry_count > 0 && ` · ${run.retry_count} ${run.retry_count === 1 ? "retry" : "retries"}`}
          </span>
        </span>
        <span className="text-right text-xs text-slate-500">
          {timeAgo(run.updated_at)}
          {run.pr_url && <span className="block text-green-700">PR ↗</span>}
        </span>
      </Link>
    </li>
  );
}

export function RunHistory({ runs, total, loading, error, onRetry }: Props) {
  return (
    <section aria-label="Run history" className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <header className="flex items-baseline justify-between border-b border-slate-200 px-4 py-3">
        <h2 className="text-base font-semibold">Your runs</h2>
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

      {loading && runs.length === 0 && !error && (
        <p className="px-4 py-6 text-sm text-slate-500">Loading runs…</p>
      )}

      {!loading && !error && runs.length === 0 && (
        <p className="px-4 py-6 text-sm text-slate-500">
          No runs yet. Enter a repository and issue number above to start one.
        </p>
      )}

      {runs.length > 0 && <ul className="divide-y divide-slate-100">{runs.map((run) => <Row key={run.run_id} run={run} />)}</ul>}
    </section>
  );
}
