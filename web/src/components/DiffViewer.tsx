import { useState } from "react";
import {
  countRows,
  diffStats,
  isDisplayable,
  limitRows,
  parseDiff,
  type DiffFile,
  type DiffLine,
} from "../lib/diff";

/** Rows drawn per file before the rest is folded behind a button, to keep the page fast. */
export const MAX_ROWS_PER_FILE = 400;

const ROW: Record<DiffLine["kind"], string> = {
  add: "bg-green-50 text-green-950",
  del: "bg-red-50 text-red-950",
  context: "bg-white text-slate-800",
  note: "bg-white italic text-slate-400",
};

const SIGN: Record<DiffLine["kind"], { mark: string; spoken: string }> = {
  add: { mark: "+", spoken: "added" },
  del: { mark: "−", spoken: "removed" },
  context: { mark: " ", spoken: "unchanged" },
  note: { mark: "", spoken: "note" },
};

const STATUS_LABEL: Record<DiffFile["status"], string | null> = {
  modified: null,
  added: "New file",
  deleted: "Deleted",
  renamed: "Renamed",
};

function Row({ line }: { line: DiffLine }) {
  const sign = SIGN[line.kind];
  return (
    <tr data-kind={line.kind} className={ROW[line.kind]}>
      <td className="w-10 select-none px-2 text-right align-top text-slate-400">{line.oldNo ?? ""}</td>
      <td className="w-10 select-none px-2 text-right align-top text-slate-400">{line.newNo ?? ""}</td>
      <td className="w-5 select-none text-center align-top font-semibold">
        <span aria-hidden="true">{sign.mark}</span>
        <span className="sr-only">{sign.spoken}: </span>
      </td>
      <td className="whitespace-pre-wrap break-all pr-3 align-top">{line.text}</td>
    </tr>
  );
}

function FileBlock({ file }: { file: DiffFile }) {
  const [showAll, setShowAll] = useState(false);
  const total = countRows(file.hunks);
  const folded = !showAll && total > MAX_ROWS_PER_FILE;
  const shown = folded ? limitRows(file.hunks, MAX_ROWS_PER_FILE) : file.hunks;
  const label = STATUS_LABEL[file.status];
  const changed = file.additions + file.deletions;
  const addShare = changed === 0 ? 50 : (file.additions / changed) * 100;

  return (
    <details open className="animate-fade-up overflow-hidden rounded-2xl border border-slate-200/80 bg-white shadow-card">
      <summary className="flex cursor-pointer flex-wrap items-center gap-x-3 gap-y-1 border-b border-slate-100 bg-slate-50/95 px-4 py-2.5 text-sm backdrop-blur">
        <span className="break-all font-mono font-medium text-slate-900">{file.path}</span>
        {label && (
          <span className="rounded bg-slate-200 px-1.5 py-0.5 text-xs font-medium text-slate-700">{label}</span>
        )}
        <span className="ml-auto flex items-center gap-3 font-mono text-xs">
          <svg
            aria-hidden="true"
            viewBox="0 0 100 4"
            preserveAspectRatio="none"
            className="hidden h-1.5 w-20 overflow-hidden rounded-full bg-slate-200 sm:block"
          >
            <rect x={0} y={0} width={addShare} height={4} className="fill-green-500" />
            <rect x={addShare} y={0} width={100 - addShare} height={4} className="fill-red-400" />
          </svg>
          <span className="text-green-700">+{file.additions}</span>
          <span className="text-red-700">−{file.deletions}</span>
        </span>
      </summary>

      {file.binary && <p className="px-4 py-3 text-sm text-slate-500">Binary file: its contents are not shown.</p>}
      {!file.binary && file.hunks.length === 0 && (
        <p className="px-4 py-3 text-sm text-slate-500">
          {file.status === "renamed" ? "Renamed without changing its contents." : "No line changes to show."}
        </p>
      )}

      {file.hunks.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse font-mono text-xs leading-5">
            <caption className="sr-only">Changes in {file.path}</caption>
            {shown.map((hunk, hunkIndex) => (
              <tbody key={`${hunkIndex}-${hunk.header}`}>
                <tr className="bg-indigo-50 text-indigo-900">
                  <td colSpan={4} className="whitespace-pre-wrap break-all px-3 py-1">
                    {hunk.header}
                  </td>
                </tr>
                {hunk.lines.map((line, index) => (
                  <Row key={index} line={line} />
                ))}
              </tbody>
            ))}
          </table>
        </div>
      )}

      {folded && (
        <div className="border-t border-slate-200 bg-slate-50 px-4 py-2">
          <button
            type="button"
            onClick={() => setShowAll(true)}
            className="text-sm font-medium text-indigo-700 hover:text-indigo-900"
          >
            Show the other {total - MAX_ROWS_PER_FILE} lines
          </button>
        </div>
      )}
    </details>
  );
}

/** A patch shown the way GitHub's "Files changed" tab shows it. */
export function DiffViewer({ diff }: { diff: string | null }) {
  if (!diff || !diff.trim()) return null;
  const files = parseDiff(diff);
  const readable = isDisplayable(files);
  const stats = diffStats(files);

  return (
    <section aria-label="Proposed change" className="space-y-3">
      <header className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">Proposed change</h3>
        {readable && (
          <p className="text-sm text-slate-600">
            {stats.files} {stats.files === 1 ? "file" : "files"} changed,{" "}
            <span className="font-medium text-green-700">+{stats.additions}</span>{" "}
            <span className="font-medium text-red-700">−{stats.deletions}</span>
          </p>
        )}
      </header>

      {readable ? (
        files.map((file) => <FileBlock key={file.key} file={file} />)
      ) : (
        <div>
          <p className="mb-2 text-sm text-amber-800">
            This change could not be formatted, so it is shown as plain text.
          </p>
          <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-slate-200 bg-white p-4 text-xs">
            {diff}
          </pre>
        </div>
      )}
    </section>
  );
}
