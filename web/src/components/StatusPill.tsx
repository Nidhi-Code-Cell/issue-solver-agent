import { statusView, type Tone } from "../lib/status";

const TONES: Record<Tone, string> = {
  blue: "bg-blue-100 text-blue-800 ring-blue-200",
  amber: "bg-amber-100 text-amber-900 ring-amber-300",
  green: "bg-green-100 text-green-800 ring-green-200",
  red: "bg-red-100 text-red-800 ring-red-200",
  slate: "bg-slate-100 text-slate-700 ring-slate-200",
};

export function StatusPill({ status }: { status: string }) {
  const view = statusView(status);
  return (
    <span
      data-status={status}
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${TONES[view.tone]}`}
    >
      {view.busy && (
        <span
          aria-hidden="true"
          className="h-3 w-3 animate-spin rounded-full border-2 border-current border-t-transparent"
        />
      )}
      {view.label}
    </span>
  );
}
