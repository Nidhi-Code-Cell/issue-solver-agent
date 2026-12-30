import { useMemo } from "react";
import { Link, useParams } from "react-router-dom";
import type { RunDetail } from "../api/types";
import { CancelButton } from "../components/CancelButton";
import { DecisionBar } from "../components/DecisionBar";
import { DiffViewer } from "../components/DiffViewer";
import { ErrorBanner } from "../components/ErrorBanner";
import { Icon } from "../components/Icon";
import { ProgressBar } from "../components/ProgressBar";
import { ReasoningPanel } from "../components/ReasoningPanel";
import { StatusPill } from "../components/StatusPill";
import { TestPanel } from "../components/TestPanel";
import { Timeline } from "../components/Timeline";
import { useRun } from "../hooks/useRun";
import { explainFailure } from "../lib/failureHints";
import { isWorking } from "../lib/status";
import { buildTimeline, currentStep } from "../lib/timeline";
import { shortRepo } from "../lib/validation";

function Notice({ tone, children }: { tone: "amber" | "slate"; children: React.ReactNode }) {
  const colours =
    tone === "amber"
      ? "border-amber-200 bg-amber-50 text-amber-900"
      : "border-slate-200 bg-white text-slate-700";
  return (
    <p className={`flex items-start gap-3 rounded-xl border px-4 py-3 text-sm shadow-sm ${colours}`}>
      <Icon
        name={tone === "amber" ? "eye" : "info"}
        className={`mt-0.5 h-4 w-4 shrink-0 ${tone === "amber" ? "text-amber-600" : "text-slate-400"}`}
      />
      <span className="min-w-0">{children}</span>
    </p>
  );
}

function PullRequestBanner({ run }: { run: RunDetail }) {
  return (
    <div
      role="status"
      className="animate-fade-up overflow-hidden rounded-2xl border border-green-200 bg-linear-to-br from-green-50 to-emerald-50 p-6 shadow-card"
    >
      <div className="flex items-start gap-4">
        <span
          aria-hidden="true"
          className="animate-pop flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-green-500 text-white shadow-lg shadow-green-500/30"
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={3} strokeLinecap="round" strokeLinejoin="round" className="h-6 w-6">
            <path d="M5 12.5l4.5 4.5L19 7" className="check-path animate-draw" />
          </svg>
        </span>
        <div className="min-w-0">
          <p className="text-lg font-semibold text-green-900">The pull request is open.</p>
          <p className="mt-1 text-sm text-green-900">
            {run.branch_name ? (
              <>
                The fix was pushed to <code className="rounded bg-white px-1.5 py-0.5 font-mono text-xs">{run.branch_name}</code>.{" "}
              </>
            ) : null}
            Review it on GitHub and merge it yourself: the agent never merges.
          </p>
          {run.pr_url && (
            <a
              href={run.pr_url}
              target="_blank"
              rel="noreferrer noopener"
              className="mt-4 inline-flex items-center gap-2 rounded-lg bg-green-600 px-4 py-2.5 text-sm font-semibold text-white shadow-md shadow-green-600/20 transition hover:-translate-y-px hover:bg-green-700 focus:outline-none focus-visible:ring-4 focus-visible:ring-green-200"
            >
              View Pull Request on GitHub →
            </a>
          )}
        </div>
      </div>
    </div>
  );
}

function Outcome({ run }: { run: RunDetail }) {
  if (run.status === "completed") return <PullRequestBanner run={run} />;
  if (run.status === "failed") {
    const hint = explainFailure(run.error_message);
    return (
      <div className="space-y-2">
        <ErrorBanner message={run.error_message ?? "The run failed."} />
        {run.branch_name && (
          <Notice tone="amber">
            The branch <code className="rounded bg-white px-1">{run.branch_name}</code> was already pushed to GitHub.
            You can open a pull request from it by hand.
          </Notice>
        )}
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
        The tests passed and the agent is waiting for you. Review the change below, then approve or reject it in the
        box at the bottom of this page.
      </Notice>
    );
  }
  return null;
}

/** Follows one run: what the agent is doing now, what it concluded, and, at the end, your decision. */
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
    <div className="space-y-6">
      <Link
        to="/"
        className="inline-flex items-center rounded-md text-sm font-medium text-indigo-700 transition hover:text-indigo-900 focus:outline-none focus-visible:ring-4 focus-visible:ring-indigo-100"
      >
        ← All runs
      </Link>

      {loading && !run && (
        <div className="space-y-3" aria-hidden="true">
          <div className="skeleton h-28 rounded-2xl" />
          <div className="skeleton h-48 rounded-2xl" />
        </div>
      )}
      {loading && !run && <p className="sr-only">Loading run…</p>}
      {error && <ErrorBanner message={error.message} onRetry={error.kind === "not_found" ? undefined : refresh} />}

      {run && (
        <>
          <header className="animate-fade-up rounded-2xl border border-slate-200/80 bg-white p-6 shadow-card sm:p-7">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-xl font-semibold tracking-tight text-slate-900">
                {run.issue_title ?? `Issue #${run.issue_number}`}
              </h2>
              <StatusPill status={run.status} />
            </div>
            <p className="mt-1.5 text-sm text-slate-600">
              {shortRepo(run.repo_url)} · issue #{run.issue_number} · attempt {run.retry_count + 1} of{" "}
              {run.max_retries + 1}
            </p>
            {steps.length > 0 && <ProgressBar steps={steps} />}
            {now && (
              <p
                aria-live="polite"
                className="mt-4 flex items-center gap-2.5 rounded-lg bg-indigo-50/70 px-3.5 py-2.5 text-sm text-slate-700 ring-1 ring-inset ring-indigo-100"
              >
                {working && (
                  <span aria-hidden="true" className="relative flex h-2.5 w-2.5">
                    <span className="absolute inline-flex h-full w-full rounded-full bg-indigo-400 animate-pulse-ring" />
                    <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-indigo-500" />
                  </span>
                )}
                <span>
                  <span className="font-medium">Now:</span> {now.label}
                </span>
              </p>
            )}
            {working && (
              <div className="mt-4">
                <CancelButton runId={run.run_id} onDone={refresh} />
              </div>
            )}
          </header>

          <Outcome run={run} />

          {steps.length > 0 && (
            <section
              aria-label="Progress"
              className="animate-fade-up rounded-2xl border border-slate-200/80 bg-white p-6 shadow-card"
            >
              <h3 className="mb-5 text-xs font-semibold uppercase tracking-wider text-slate-500">Progress</h3>
              <Timeline steps={steps} maxAttempts={run.max_retries + 1} />
            </section>
          )}

          <ReasoningPanel rootCause={run.root_cause} plan={run.implementation_plan} working={working} />

          <DiffViewer diff={run.diff_patch} />
          <TestPanel
            passed={run.test_passed}
            output={run.test_output}
            sandboxImage={run.sandbox_image}
            setupCommand={run.setup_command}
          />

          {run.status === "awaiting_approval" && <DecisionBar run={run} onDecided={refresh} />}
        </>
      )}
    </div>
  );
}
