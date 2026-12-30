import type { RunSummary } from "../api/types";
import { computeStats, type Outcome } from "../lib/stats";
import { Icon, type IconName } from "./Icon";

const OUTCOMES: { key: Outcome; label: string; fill: string; dot: string }[] = [
  { key: "opened", label: "Opened a PR", fill: "fill-green-500", dot: "bg-green-500" },
  { key: "waiting", label: "Waiting on you", fill: "fill-amber-400", dot: "bg-amber-400" },
  { key: "active", label: "In progress", fill: "fill-blue-500", dot: "bg-blue-500" },
  { key: "failed", label: "Not fixed", fill: "fill-red-400", dot: "bg-red-400" },
  { key: "stopped", label: "Stopped", fill: "fill-slate-300", dot: "bg-slate-300" },
];

function Tile({
  icon,
  label,
  value,
  tint,
}: {
  icon: IconName;
  label: string;
  value: string;
  tint: string;
}) {
  return (
    <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-card">
      <span className={`flex h-9 w-9 items-center justify-center rounded-xl text-white shadow-sm ${tint}`}>
        <Icon name={icon} className="h-[18px] w-[18px]" />
      </span>
      <p className="mt-3 text-2xl font-bold tracking-tight text-slate-900">{value}</p>
      <p className="text-xs font-medium text-slate-500">{label}</p>
    </div>
  );
}

/** One stacked bar showing how the runs ended up, drawn as an SVG so it needs no inline style. */
function OutcomeBar({ counts, counted }: { counts: Record<Outcome, number>; counted: number }) {
  const segments = OUTCOMES.filter((o) => counts[o.key] > 0).map((outcome, index, shown) => {
    const before = shown.slice(0, index).reduce((sum, o) => sum + counts[o.key], 0);
    return { outcome, x: (before / counted) * 100, width: (counts[outcome.key] / counted) * 100 };
  });
  const description = segments.map(({ outcome }) => `${outcome.label} ${counts[outcome.key]}`).join(", ");
  return (
    <div>
      <svg
        role="img"
        aria-label={`How your runs ended: ${description}`}
        viewBox="0 0 100 4"
        preserveAspectRatio="none"
        className="h-3 w-full overflow-hidden rounded-full bg-slate-100"
      >
        {segments.map(({ outcome, x, width }) => (
          <rect key={outcome.key} x={x} y={0} width={width} height={4} className={outcome.fill} />
        ))}
      </svg>
      <ul className="mt-3 flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-slate-600">
        {OUTCOMES.filter((o) => counts[o.key] > 0).map((outcome) => (
          <li key={outcome.key} className="inline-flex items-center gap-1.5">
            <span aria-hidden="true" className={`h-2.5 w-2.5 rounded-full ${outcome.dot}`} />
            {`${outcome.label} · ${counts[outcome.key]}`}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Seven small bars, one per day, for how busy the agent has been. */
function WeekChart({ days }: { days: { key: string; label: string; count: number }[] }) {
  const top = Math.max(1, ...days.map((day) => day.count));
  const description = days.map((day) => `${day.label} ${day.count}`).join(", ");
  return (
    <div>
      <svg
        role="img"
        aria-label={`Runs started in the last 7 days: ${description}`}
        viewBox="0 0 140 44"
        preserveAspectRatio="none"
        className="h-16 w-full"
      >
        {days.map((day, index) => {
          const height = day.count === 0 ? 2 : 4 + (day.count / top) * 38;
          const isToday = index === days.length - 1;
          return (
            <rect
              key={day.key}
              x={index * 20 + 3}
              y={44 - height}
              width={14}
              height={height}
              rx={3}
              className={day.count === 0 ? "fill-slate-200" : isToday ? "fill-violet-500" : "fill-indigo-400"}
            >
              <title>{`${day.label}: ${day.count}`}</title>
            </rect>
          );
        })}
      </svg>
      <div aria-hidden="true" className="mt-1 grid grid-cols-7 text-center text-[10px] font-medium text-slate-400">
        {days.map((day) => (
          <span key={day.key}>{day.label}</span>
        ))}
      </div>
    </div>
  );
}

/** An at-a-glance overview of the runs on the page: totals, how they ended and recent activity. */
export function RunStats({ runs, total }: { runs: RunSummary[]; total: number }) {
  if (runs.length === 0) return null;
  const stats = computeStats(runs);
  const shownNote = total > runs.length ? `Based on your latest ${runs.length} of ${total} runs.` : null;

  return (
    <section aria-label="Overview" className="animate-fade-up space-y-4">
      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
        <Tile icon="chart" label="Total runs" value={String(total)} tint="bg-linear-to-br from-indigo-500 to-violet-600" />
        <Tile
          icon="pullRequest"
          label="Pull requests opened"
          value={String(stats.byOutcome.opened)}
          tint="bg-linear-to-br from-green-500 to-emerald-600"
        />
        <Tile
          icon="eye"
          label="Waiting on you"
          value={String(stats.byOutcome.waiting)}
          tint="bg-linear-to-br from-amber-400 to-orange-500"
        />
        <Tile
          icon="bolt"
          label="Fix rate"
          value={stats.fixRate === null ? "–" : `${stats.fixRate}%`}
          tint="bg-linear-to-br from-fuchsia-500 to-pink-500"
        />
      </div>
      <div className="grid gap-4 md:grid-cols-5">
        <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-card md:col-span-3">
          <h3 className="mb-4 text-xs font-semibold uppercase tracking-wider text-slate-500">How your runs ended</h3>
          <OutcomeBar counts={stats.byOutcome} counted={stats.counted} />
        </div>
        <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-card md:col-span-2">
          <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500">Last 7 days</h3>
          <WeekChart days={stats.days} />
        </div>
      </div>
      {shownNote && <p className="text-center text-xs text-slate-400">{shownNote}</p>}
    </section>
  );
}
