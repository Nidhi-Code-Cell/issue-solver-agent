import { Markdown } from "./Markdown";

interface Props {
  rootCause: string | null;
  plan: string | null;
  /** The agent is still working, so a missing answer means "not yet" rather than "none". */
  working: boolean;
}

function Card({ title, text, working }: { title: string; text: string | null; working: boolean }) {
  if (!text && !working) return null;
  return (
    <section aria-label={title} className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500">{title}</h3>
      <div className="mt-3">
        {text ? (
          <Markdown text={text} />
        ) : (
          <p className="text-sm italic text-slate-400">The agent has not worked this out yet…</p>
        )}
      </div>
    </section>
  );
}

/** What the agent concluded: why the bug happens and the steps it decided to take. */
export function ReasoningPanel({ rootCause, plan, working }: Props) {
  if (!rootCause && !plan && !working) return null;
  return (
    <div className="space-y-4">
      <Card title="Root cause" text={rootCause} working={working} />
      <Card title="Implementation plan" text={plan} working={working && !plan} />
    </div>
  );
}
