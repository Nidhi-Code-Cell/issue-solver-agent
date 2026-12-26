import { Link, useParams } from "react-router-dom";
import { apiBaseUrl } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { StatusPill } from "../components/StatusPill";
import { useRun } from "../hooks/useRun";
import { shortRepo } from "../lib/validation";

function Section({ title, text }: { title: string; text: string | null }) {
  if (!text) return null;
  return (
    <details className="rounded-lg border border-slate-200 bg-white p-4" open>
      <summary className="cursor-pointer text-sm font-semibold">{title}</summary>
      <pre className="mt-3 max-h-96 overflow-auto whitespace-pre-wrap break-words text-xs text-slate-800">
        {text}
      </pre>
    </details>
  );
}

/** The basic run page. TASK-019 adds live progress and TASK-020 the review and approval screen. */
export function RunPage() {
  const { runId = "" } = useParams();
  const { run, loading, error } = useRun(runId);

  return (
    <div className="space-y-4">
      <Link to="/" className="text-sm font-medium text-blue-700 hover:text-blue-900">
        ← All runs
      </Link>

      {loading && !run && <p className="text-sm text-slate-500">Loading run…</p>}
      {error && <ErrorBanner message={error.message} />}

      {run && (
        <>
          <header className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-lg font-semibold">
                {run.issue_title ?? `Issue #${run.issue_number}`}
              </h2>
              <StatusPill status={run.status} />
            </div>
            <p className="mt-1 text-sm text-slate-600">
              {shortRepo(run.repo_url)} · issue #{run.issue_number} · attempt {run.retry_count + 1} of{" "}
              {run.max_retries + 1}
            </p>
            {run.pr_url && (
              <a
                href={run.pr_url}
                target="_blank"
                rel="noreferrer noopener"
                className="mt-4 inline-block rounded-md bg-green-600 px-4 py-2 text-sm font-semibold text-white hover:bg-green-700"
              >
                View Pull Request on GitHub →
              </a>
            )}
          </header>

          {run.error_message && <ErrorBanner message={run.error_message} />}

          {run.status === "awaiting_approval" && (
            <p className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
              The tests passed and the agent is waiting for you. Review the change below. Approving and
              rejecting from this screen arrives in the next update; for now use{" "}
              <a className="font-medium underline" href={`${apiBaseUrl()}/docs`} target="_blank" rel="noreferrer noopener">
                the API page
              </a>
              .
            </p>
          )}

          <Section title="Root cause" text={run.root_cause} />
          <Section title="Plan" text={run.implementation_plan} />
          <Section title="Proposed change" text={run.diff_patch} />
          <Section title="Test output" text={run.test_output} />
        </>
      )}
    </div>
  );
}
