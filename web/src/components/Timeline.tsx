import type { StepState, TimelineStep } from "../lib/timeline";
import { Icon, type IconName } from "./Icon";

interface Props {
  steps: TimelineStep[];
  /** Patch and test steps say "attempt 2 of N" when there is more than one try. */
  maxAttempts: number;
}

const ATTEMPT_OF_TOTAL = new Set(["generate_and_apply_patch", "run_tests_in_sandbox"]);

const DOT: Record<StepState, string> = {
  done: "bg-green-100 text-green-700 ring-green-300",
  running: "bg-blue-50 text-blue-700 ring-blue-300",
  waiting: "bg-amber-100 text-amber-800 ring-amber-300",
  warning: "bg-amber-100 text-amber-800 ring-amber-300",
  failed: "bg-red-100 text-red-700 ring-red-300",
  cancelled: "bg-slate-100 text-slate-600 ring-slate-300",
  pending: "bg-white text-slate-300 ring-slate-200",
};

const SPOKEN: Record<StepState, string> = {
  done: "done",
  running: "in progress",
  waiting: "waiting for you",
  warning: "did not pass",
  failed: "failed",
  cancelled: "stopped",
  pending: "not started",
};

const TEXT: Record<StepState, string> = {
  done: "text-slate-800",
  running: "font-medium text-slate-900",
  waiting: "font-medium text-amber-900",
  warning: "font-medium text-amber-900",
  failed: "font-medium text-red-800",
  cancelled: "text-slate-600",
  pending: "text-slate-400",
};

function Dot({ state }: { state: StepState }) {
  let icon: IconName | null = null;
  if (state === "done") icon = "check";
  else if (state === "failed") icon = "x";
  else if (state === "warning") icon = "alert";
  else if (state === "waiting") icon = "clock";
  else if (state === "cancelled") icon = "x";
  return (
    <span
      aria-hidden="true"
      className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-bold ring-1 ring-inset transition ${DOT[state]} ${
        state === "running" ? "animate-pulse-ring" : ""
      }`}
    >
      {state === "running" ? (
        <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent" />
      ) : icon ? (
        <Icon name={icon} className="h-3.5 w-3.5" />
      ) : (
        <span className="h-1.5 w-1.5 rounded-full bg-slate-300" />
      )}
    </span>
  );
}

function title(step: TimelineStep, maxAttempts: number): string {
  if (step.attempt === null) return step.label;
  const of = ATTEMPT_OF_TOTAL.has(step.node) && maxAttempts > 1 ? ` of ${maxAttempts}` : "";
  return `${step.label} (attempt ${step.attempt}${of})`;
}

/** The agent's steps, top to bottom, with what each one is doing or found. */
export function Timeline({ steps, maxAttempts }: Props) {
  if (steps.length === 0) return null;
  return (
    <ol aria-label="Agent progress" className="relative space-y-5">
      {steps.map((step, index) => (
        <li
          key={step.key}
          data-state={step.state}
          data-node={step.node}
          aria-current={step.state === "running" || step.state === "waiting" ? "step" : undefined}
          className="relative flex gap-3.5"
        >
          {index < steps.length - 1 && (
            <span
              aria-hidden="true"
              className={`absolute left-3.5 top-7 -ml-px h-[calc(100%-0.25rem)] w-0.5 rounded-full ${
                step.state === "done" ? "bg-green-300" : "bg-slate-200"
              }`}
            />
          )}
          <Dot state={step.state} />
          <div className="min-w-0 pb-1 pt-0.5">
            <p className={`text-sm ${TEXT[step.state]}`}>
              {title(step, maxAttempts)}
              <span className="sr-only"> ({SPOKEN[step.state]})</span>
              {step.seconds !== null && step.seconds > 0 && (
                <span className="ml-2 rounded-full bg-slate-100 px-1.5 py-0.5 text-[11px] font-normal text-slate-500">
                  {step.seconds}s
                </span>
              )}
            </p>
            {step.detail && <p className="mt-1 break-words text-xs leading-relaxed text-slate-500">{step.detail}</p>}
          </div>
        </li>
      ))}
    </ol>
  );
}
