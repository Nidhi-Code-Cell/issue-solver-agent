import { useRef, useState } from "react";
import { ApiError, decideRun } from "../api/client";
import type { RunDetail } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import {
  MAX_REVIEWER_CHARS,
  loadReviewer,
  saveReviewer,
  validateDecision,
  type DecisionErrors,
} from "../lib/reviewer";
import { shortRepo } from "../lib/validation";
import { ErrorBanner } from "./ErrorBanner";
import { Icon } from "./Icon";

interface Props {
  run: RunDetail;
  /** Called once the server answered (or may have), so the page can show the real state. */
  onDecided: () => void;
}

type Mode = "idle" | "confirm-approve" | "confirm-reject" | "sending-approve" | "sending-reject" | "sent";

const INPUT =
  "mt-1.5 block w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm shadow-sm transition " +
  "focus:border-indigo-500 focus:outline-none focus:ring-4 focus:ring-indigo-100 disabled:bg-slate-100 " +
  "aria-[invalid=true]:border-red-400";

/** The branch name the agent will push, as documented in SECURITY.md. */
function branchPreview(run: RunDetail): string {
  return `fix/issue-${run.issue_number}-${run.run_id.slice(0, 8)}`;
}

/** Approve or reject a patch. Sticks to the bottom of the screen while the page is scrolled. */
export function DecisionBar({ run, onDecided }: Props) {
  const { state: auth } = useAuth();
  // With sign-in on, the server records the signed-in account as the reviewer whatever is sent, so
  // the box says so instead of asking for a name that would be ignored.
  const signedInAs = auth.status === "signed_in" ? auth.user.login : null;
  const [typedReviewer, setReviewer] = useState(loadReviewer);
  const reviewer = signedInAs ?? typedReviewer;
  const [comment, setComment] = useState("");
  const [errors, setErrors] = useState<DecisionErrors>({});
  const [mode, setMode] = useState<Mode>("idle");
  const [message, setMessage] = useState<string | null>(null);
  const inFlight = useRef(false); // state updates are async; this stops two clicks in the same instant

  const sending = mode === "sending-approve" || mode === "sending-reject";
  const locked = sending || mode === "sent";

  function askToConfirm(next: "confirm-approve" | "confirm-reject") {
    const found = validateDecision(reviewer, comment);
    setErrors(found);
    setMessage(null);
    if (Object.keys(found).length === 0) setMode(next);
  }

  async function send(approved: boolean) {
    if (inFlight.current) return;
    const found = validateDecision(reviewer, comment);
    if (Object.keys(found).length > 0) {
      setErrors(found);
      setMode("idle");
      return;
    }
    inFlight.current = true;
    setMessage(null);
    setMode(approved ? "sending-approve" : "sending-reject");
    try {
      const note = comment.trim();
      await decideRun(run.run_id, { approved, reviewer: reviewer.trim(), ...(note ? { comment: note } : {}) });
      if (!signedInAs) saveReviewer(reviewer.trim());
      setMode("sent");
      onDecided();
    } catch (caught) {
      const error = caught instanceof ApiError ? caught : new ApiError("server", "Unexpected error.");
      setMode("idle");
      if (error.kind === "validation") {
        const mapped: DecisionErrors = {};
        if (error.fieldErrors.reviewer) mapped.reviewer = error.fieldErrors.reviewer;
        if (error.fieldErrors.comment) mapped.comment = error.fieldErrors.comment;
        setErrors(mapped);
        if (Object.keys(mapped).length === 0) setMessage(error.message);
      } else if (error.kind === "network" || error.kind === "server") {
        // The server may have finished the job even though the answer never arrived.
        setMessage(
          `${error.message} The decision may still have gone through, so the page is checking the run's status. ` +
            "Sending it again is safe: the server refuses a second decision.",
        );
        onDecided();
      } else {
        setMessage(error.message); // 409: already decided or cancelled; 404: gone
        onDecided();
      }
    } finally {
      inFlight.current = false;
    }
  }

  return (
    <section
      aria-label="Your decision"
      className="animate-fade-up sticky bottom-4 z-10 rounded-2xl border border-indigo-200 bg-white/95 p-6 shadow-lift ring-1 ring-indigo-100 backdrop-blur"
    >
      <h3 className="flex items-center gap-2.5 text-lg font-semibold tracking-tight text-slate-900">
        <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600 ring-1 ring-inset ring-indigo-100">
          <Icon name="eye" className="h-4 w-4" />
        </span>
        Your decision
      </h3>
      <p className="mt-1 text-sm text-slate-600">
        Nothing is pushed until you approve. Approving opens a pull request that you review and merge on GitHub.
      </p>

      <div className="mt-4 grid gap-4 sm:grid-cols-[14rem_1fr]">
        <div>
          {signedInAs ? (
            <>
              <p className="block text-sm font-medium text-slate-700">Deciding as</p>
              <p className="mt-1 rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-800">
                Approving as @{signedInAs}
              </p>
              <p className="mt-1 text-xs text-slate-500">Your GitHub account is recorded with your decision.</p>
            </>
          ) : (
            <>
              <label htmlFor="reviewer" className="block text-sm font-medium text-slate-700">
                Your name
              </label>
              <input
                id="reviewer"
                type="text"
                value={reviewer}
                maxLength={MAX_REVIEWER_CHARS + 20}
                disabled={locked || mode.startsWith("confirm")}
                aria-invalid={Boolean(errors.reviewer)}
                aria-describedby="reviewer-help"
                onChange={(event) => {
                  setReviewer(event.target.value);
                  setErrors((current) => ({ ...current, reviewer: undefined }));
                }}
                className={INPUT}
              />
              <p id="reviewer-help" className={`mt-1 text-xs ${errors.reviewer ? "text-red-600" : "text-slate-500"}`}>
                {errors.reviewer ?? "Recorded with your decision."}
              </p>
            </>
          )}
        </div>
        <div>
          <label htmlFor="comment" className="block text-sm font-medium text-slate-700">
            Comment (optional)
          </label>
          <textarea
            id="comment"
            rows={2}
            value={comment}
            disabled={locked || mode.startsWith("confirm")}
            aria-invalid={Boolean(errors.comment)}
            aria-describedby="comment-help"
            onChange={(event) => {
              setComment(event.target.value);
              setErrors((current) => ({ ...current, comment: undefined }));
            }}
            className={INPUT}
          />
          <p id="comment-help" className={`mt-1 text-xs ${errors.comment ? "text-red-600" : "text-slate-500"}`}>
            {errors.comment ?? "Saved with the decision, for example why you rejected the change."}
          </p>
        </div>
      </div>

      {message && (
        <div className="mt-3">
          <ErrorBanner message={message} />
        </div>
      )}

      <div className="mt-4" aria-live="polite">
        {mode === "idle" && (
          <div className="flex flex-wrap gap-3">
            <button
              type="button"
              onClick={() => askToConfirm("confirm-approve")}
              className="rounded-lg bg-green-600 px-5 py-2.5 text-sm font-semibold text-white shadow-md shadow-green-600/20 transition hover:-translate-y-px hover:bg-green-700 focus:outline-none focus-visible:ring-4 focus-visible:ring-green-200 active:translate-y-0"
            >
              Approve &amp; open PR
            </button>
            <button
              type="button"
              onClick={() => askToConfirm("confirm-reject")}
              className="rounded-lg border border-red-200 bg-white px-5 py-2.5 text-sm font-semibold text-red-700 shadow-sm transition hover:border-red-300 hover:bg-red-50 focus:outline-none focus-visible:ring-4 focus-visible:ring-red-100"
            >
              Reject
            </button>
          </div>
        )}

        {mode === "confirm-approve" && (
          <div role="group" aria-label="Confirm approval" className="space-y-3">
            <p className="text-sm text-slate-800">
              This pushes the branch <code className="rounded bg-slate-100 px-1">{branchPreview(run)}</code> to{" "}
              <strong>{shortRepo(run.repo_url)}</strong> and opens a pull request. It is never merged for you.
            </p>
            <div className="flex flex-wrap gap-3">
              <button
                type="button"
                onClick={() => void send(true)}
                className="rounded-lg bg-green-600 px-5 py-2.5 text-sm font-semibold text-white shadow-md shadow-green-600/20 transition hover:bg-green-700 focus:outline-none focus-visible:ring-4 focus-visible:ring-green-200"
              >
                Yes, approve and open the PR
              </button>
              <button
                type="button"
                onClick={() => setMode("idle")}
                className="rounded-lg border border-slate-300 bg-white px-5 py-2.5 text-sm font-medium text-slate-700 shadow-sm transition hover:bg-slate-50 focus:outline-none focus-visible:ring-4 focus-visible:ring-slate-200"
              >
                Go back
              </button>
            </div>
          </div>
        )}

        {mode === "confirm-reject" && (
          <div role="group" aria-label="Confirm rejection" className="space-y-3">
            <p className="text-sm text-slate-800">
              Reject this change? Nothing is pushed and the run ends. You can start a new run afterwards.
            </p>
            <div className="flex flex-wrap gap-3">
              <button
                type="button"
                onClick={() => void send(false)}
                className="rounded-lg bg-red-600 px-5 py-2.5 text-sm font-semibold text-white shadow-md shadow-red-600/20 transition hover:bg-red-700 focus:outline-none focus-visible:ring-4 focus-visible:ring-red-200"
              >
                Yes, reject it
              </button>
              <button
                type="button"
                onClick={() => setMode("idle")}
                className="rounded-lg border border-slate-300 bg-white px-5 py-2.5 text-sm font-medium text-slate-700 shadow-sm transition hover:bg-slate-50 focus:outline-none focus-visible:ring-4 focus-visible:ring-slate-200"
              >
                Go back
              </button>
            </div>
          </div>
        )}

        {sending && (
          <p role="status" className="flex items-center gap-2 text-sm text-slate-700">
            <span
              aria-hidden="true"
              className="h-4 w-4 animate-spin rounded-full border-2 border-blue-600 border-t-transparent"
            />
            {mode === "sending-approve"
              ? "Pushing the branch and opening the pull request. This can take up to a minute…"
              : "Rejecting the change…"}
          </p>
        )}

        {mode === "sent" && (
          <p role="status" className="text-sm text-slate-700">
            Decision sent. Updating this page…
          </p>
        )}
      </div>
    </section>
  );
}
