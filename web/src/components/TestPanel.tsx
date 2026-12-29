import { testSummary } from "../lib/testSummary";
import { Icon } from "./Icon";

interface Props {
  passed: boolean | null;
  output: string | null;
  sandboxImage: string | null;
  setupCommand: string | null;
}

function Badge({ passed }: { passed: boolean | null }) {
  if (passed === true) {
    return <span className="rounded-full bg-green-100 px-2.5 py-0.5 text-xs font-semibold text-green-800 ring-1 ring-inset ring-green-200">Tests passed</span>;
  }
  if (passed === false) {
    return <span className="rounded-full bg-red-100 px-2.5 py-0.5 text-xs font-semibold text-red-800 ring-1 ring-inset ring-red-200">Tests failed</span>;
  }
  return <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-semibold text-slate-700 ring-1 ring-inset ring-slate-200">No test result</span>;
}

/** The result of running the repository's tests in the Docker sandbox, with the full log on demand. */
export function TestPanel({ passed, output, sandboxImage, setupCommand }: Props) {
  if (passed === null && !output) return null;
  const summary = testSummary(output);
  const context = [
    sandboxImage ? `image ${sandboxImage}` : null,
    setupCommand ? `after running ${setupCommand}` : null,
  ].filter(Boolean);

  return (
    <section aria-label="Test results" className="animate-fade-up rounded-2xl border border-slate-200/80 bg-white p-6 shadow-card">
      <div className="flex flex-wrap items-center gap-3">
        <h3 className="flex items-center gap-2.5 text-xs font-semibold uppercase tracking-wider text-slate-500">
          <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600 ring-1 ring-inset ring-indigo-100">
            <Icon name="flask" className="h-3.5 w-3.5" />
          </span>
          Docker test run
        </h3>
        <Badge passed={passed} />
        {summary && <span className="font-mono text-xs text-slate-600">{summary}</span>}
      </div>
      {context.length > 0 && <p className="mt-1 text-xs text-slate-500">Ran in {context.join(", ")}.</p>}

      {output && (
        <details className="mt-3">
          <summary className="cursor-pointer text-sm font-medium text-indigo-700 transition hover:text-indigo-900">
            Show the full test log
          </summary>
          <pre
            tabIndex={0}
            aria-label="Test log"
            className="mt-3 max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-xl bg-slate-900 p-4 font-mono text-xs leading-relaxed text-slate-100 shadow-inner"
          >
            {output}
          </pre>
        </details>
      )}
    </section>
  );
}
