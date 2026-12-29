import { Icon, type IconName } from "./Icon";
import { Markdown } from "./Markdown";

interface Props {
  rootCause: string | null;
  plan: string | null;
  /** The agent is still working, so a missing answer means "not yet" rather than "none". */
  working: boolean;
}

const ICON: Record<string, IconName> = { "Root cause": "search", "Implementation plan": "sparkle" };

function Card({ title, text, working }: { title: string; text: string | null; working: boolean }) {
  if (!text && !working) return null;
  return (
    <section aria-label={title} className="animate-fade-up rounded-2xl border border-slate-200/80 bg-white p-6 shadow-card">
      <h3 className="flex items-center gap-2.5 text-xs font-semibold uppercase tracking-wider text-slate-500">
        <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600 ring-1 ring-inset ring-indigo-100">
          <Icon name={ICON[title] ?? "info"} className="h-3.5 w-3.5" />
        </span>
        {title}
      </h3>
      <div className="mt-4">
        {text ? (
          <Markdown text={text} />
        ) : (
          <div className="space-y-2" aria-hidden="true">
            <div className="skeleton h-3 w-11/12 rounded" />
            <div className="skeleton h-3 w-9/12 rounded" />
          </div>
        )}
        {!text && <p className="mt-2 text-sm italic text-slate-400">The agent has not worked this out yet…</p>}
      </div>
    </section>
  );
}

/** What the agent concluded: why the bug happens and the steps it decided to take. */
export function ReasoningPanel({ rootCause, plan, working }: Props) {
  if (!rootCause && !plan && !working) return null;
  return (
    <div className="space-y-5">
      <Card title="Root cause" text={rootCause} working={working} />
      <Card title="Implementation plan" text={plan} working={working && !plan} />
    </div>
  );
}
