import { useMemo } from "react";
import { Link, useParams } from "react-router-dom";
import type { RunDetail } from "../api/types";
import { CancelButton } from "../components/CancelButton";
import { DecisionBar } from "../components/DecisionBar";
import { DiffViewer } from "../components/DiffViewer";
import { ErrorBanner } from "../components/ErrorBanner";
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
      ? "border-amber-300 bg-amber-50 text-amber-900"
      : "border-slate-200 bg-slate-50 text-slate-700";
  return <p className={`rounded-lg border px-4 py-3 text-sm ${colours}`}>{children}</p>;
}

function PullRequestBanner({ run }: { run: RunDetail }) {
  return (
    <div role="status" className="rounded-xl border border-green-300 bg-green-50 p-5">
      <p className="font-semibold text-green-900">The pull request is open.</p>
      <p className="mt-1 text-sm text-green-900">
        {run.branch_name ? (
          <>
            The fix was pushed to <code className="rounded bg-white px-1">{run.branch_name}</code>.{" "}
          </>
        ) : null}
        Review it on GitHub and merge it yourself: the agent never merges.
      </p>
      {run.pr_url && (
        <a
          href={run.pr_url}
          target="_blank"
          rel="noreferrer noopener"
          className="mt-3 inline-block rounded-md bg-green-600 px-4 py-2 text-sm font-semibold text-white hover:bg-green-700"
        >
          View Pull Request on GitHub →
        </a>
      )}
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
