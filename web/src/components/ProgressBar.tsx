import type { TimelineStep } from "../lib/timeline";

/** How far along the run is, from the steps already finished. Drawn as an SVG, so no inline style. */
export function ProgressBar({ steps }: { steps: TimelineStep[] }) {
  const total = steps.length;
  const done = steps.filter((step) => step.state === "done").length;
  const failed = steps.some((step) => step.state === "failed");
  const percent = total === 0 ? 0 : Math.round((done / total) * 100);
  return (
    <div className="mt-4">
      <div className="mb-1.5 flex items-center justify-between text-xs font-medium text-slate-500">
        <span>
          {done} of {total} steps done
        </span>
        <span>{percent}%</span>
      </div>
      <svg
        role="progressbar"
        aria-label="Steps completed"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        viewBox="0 0 100 3"
        preserveAspectRatio="none"
        className="h-2 w-full overflow-hidden rounded-full bg-slate-100"
      >
        <rect
          x={0}
          y={0}
          width={percent}
          height={3}
          className={failed ? "fill-red-400" : "fill-indigo-500"}
        />
      </svg>
    </div>
  );
}
