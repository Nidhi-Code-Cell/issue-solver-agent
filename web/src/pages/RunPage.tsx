import { useMemo } from "react";
import { Link, useParams } from "react-router-dom";
import { apiBaseUrl } from "../api/client";
import type { RunDetail } from "../api/types";
import { CancelButton } from "../components/CancelButton";
import { ErrorBanner } from "../components/ErrorBanner";
import { ReasoningPanel } from "../components/ReasoningPanel";
import { StatusPill } from "../components/StatusPill";
import { Timeline } from "../components/Timeline";
import { useRun } from "../hooks/useRun";
import { explainFailure } from "../lib/failureHints";
import { isWorking } from "../lib/status";
import { buildTimeline, currentStep } from "../lib/timeline";
import { shortRepo } from "../lib/validation";

function Section({ title, text }: { title: string; text: string | null }) {
  if (!text) return null;
  return (
    <details className="rounded-lg border border-slate-200 bg-white p-4">
      <summary className="cursor-pointer text-sm font-semibold">{title}</summary>
      <pre className="mt-3 max-h-96 overflow-auto whitespace-pre-wrap break-words text-xs text-slate-800">
        {text}
      </pre>
    </details>
  );
}

function Notice({ tone, children }: { tone: "amber" | "slate"; children: React.ReactNode }) {
  const colours =
    tone === "amber"
      ? "border-amber-300 bg-amber-50 text-amber-900"
      : "border-slate-200 bg-slate-50 text-slate-700";
  return <p className={`rounded-lg border px-4 py-3 text-sm ${colours}`}>{children}</p>;
}

function Outcome({ run }: { run: RunDetail }) {
  if (run.status === "failed") {
    const hint = explainFailure(run.error_message);
    return (
      <div className="space-y-2">
        <ErrorBanner message={run.error_message ?? "The run failed."} />
        {hint && <Notice tone="slate">{hint}</Notice>}
      </div>
    );
  }
  if (run.status === "cancelled") {
    return <Notice tone="slate">This run was cancelled. Nothing was pushed to GitHub.</Notice>;
  }
  if (run.status === "rejected") {
    return <Notice tone="slate">You rejected this change. Nothing was pushed to GitHub.</Notice>;
  }
  if (run.status === "awaiting_approval") {
    return (
      <Notice tone="amber">
        The tests passed and the agent is waiting for you. Review the change below. Approving and
        rejecting from this screen arrives in the next update; for now use{" "}
        <a
          className="font-medium underline"
          href={`${apiBaseUrl()}/docs`}
          target="_blank"
          rel="noreferrer noopener"
        >
          the API page
        </a>
        .
      </Notice>
    );
  }
  return null;
}

/** Follows one run: what the agent is doing now, what it has done, and what it concluded. */
export function RunPage() {
  const { runId = "" } = useParams();
  const { run, events, loading, error, refresh } = useRun(runId);

  const steps = useMemo(
    () => (run ? buildTimeline(events, { status: run.status, setup_command: run.setup_command }) : []),
    [events, run],
  );
  const now = currentStep(steps);
  const working = run ? isWorking(run.status) : false;

  return (
    <div className="space-y-4">
      <Link to="/" className="text-sm font-medium text-blue-700 hover:text-blue-900">
        ← All runs
      </Link>

      {loading && !run && <p className="text-sm text-slate-500">Loading run…</p>}
      {error && <ErrorBanner message={error.message} onRetry={error.kind === "not_found" ? undefined : refresh} />}

      {run && (
        <>
          <header className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-lg font-semibold">{run.issue_title ?? `Issue #${run.issue_number}`}</h2>
              <StatusPill status={run.status} />
            </div>
            <p className="mt-1 text-sm text-slate-600">
              {shortRepo(run.repo_url)} · issue #{run.issue_number} · attempt {run.retry_count + 1} of{" "}
              {run.max_retries + 1}
            </p>
            {now && (
              <p aria-live="polite" className="mt-3 text-sm text-slate-700">
                <span className="font-medium">Now:</span> {now.label}
              </p>
            )}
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
            {working && (
              <div className="mt-4">
                <CancelButton runId={run.run_id} onDone={refresh} />
              </div>
            )}
          </header>

          <Outcome run={run} />

          {steps.length > 0 && (
            <section aria-label="Progress" className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <h3 className="mb-4 text-sm font-semibold uppercase tracking-wide text-slate-500">Progress</h3>
              <Timeline steps={steps} maxAttempts={run.max_retries + 1} />
            </section>
          )}

          <ReasoningPanel rootCause={run.root_cause} plan={run.implementation_plan} working={working} />

          <Section title="Proposed change" text={run.diff_patch} />
          <Section title="Test output" text={run.test_output} />
        </>
      )}
    </div>
  );
}
