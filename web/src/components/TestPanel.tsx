import { testSummary } from "../lib/testSummary";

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
    <section aria-label="Test results" className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-center gap-3">
        <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500">Docker test run</h3>
        <Badge passed={passed} />
        {summary && <span className="font-mono text-xs text-slate-600">{summary}</span>}
      </div>
      {context.length > 0 && <p className="mt-1 text-xs text-slate-500">Ran in {context.join(", ")}.</p>}

      {output && (
        <details className="mt-3">
          <summary className="cursor-pointer text-sm font-medium text-blue-700 hover:text-blue-900">
            Show the full test log
          </summary>
          <pre
            tabIndex={0}
            aria-label="Test log"
            className="mt-2 max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-md bg-slate-900 p-3 text-xs text-slate-100"
          >
            {output}
          </pre>
        </details>
      )}
    </section>
  );
}
