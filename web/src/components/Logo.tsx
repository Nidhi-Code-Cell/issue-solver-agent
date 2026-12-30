import { BRAND_NAME } from "../lib/brand";

/**
 * The app's mark: a code branch (the fix) that merges back into the main line, with a spark for
 * the AI, on a gradient tile. Decoration only: the name is always written next to it.
 */
export function LogoMark({ className = "h-9 w-9" }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={`inline-flex shrink-0 items-center justify-center rounded-xl bg-linear-to-br from-indigo-500 via-violet-500 to-fuchsia-500 text-white shadow-md shadow-indigo-500/30 ring-1 ring-inset ring-white/25 ${className}`}
    >
      <svg viewBox="0 0 32 32" fill="none" className="h-[68%] w-[68%]">
        <g stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round">
          <circle cx="10" cy="9" r="2.4" />
          <circle cx="10" cy="23" r="2.4" />
          <circle cx="21" cy="14.5" r="2.4" />
          <path d="M10 11.4v9.2" />
          <path d="M21 16.9c0 3.4-3.1 4.4-8.6 4.9" />
        </g>
        <path
          d="M25.5 3.5l1 2.5 2.5 1-2.5 1-1 2.5-1-2.5-2.5-1 2.5-1z"
          fill="currentColor"
        />
      </svg>
    </span>
  );
}

/** The product name as a wordmark: "Patch" plain, "Pilot" in the accent gradient. */
export function Wordmark({ className = "text-lg" }: { className?: string }) {
  const split = BRAND_NAME.indexOf("Pilot");
  const first = split > 0 ? BRAND_NAME.slice(0, split) : BRAND_NAME;
  const second = split > 0 ? BRAND_NAME.slice(split) : "";
  return (
    <span className={`font-bold tracking-tight text-slate-900 ${className}`}>
      {first}
      <span className="bg-linear-to-r from-indigo-600 to-fuchsia-500 bg-clip-text text-transparent dark:from-indigo-300 dark:to-fuchsia-300">
        {second}
      </span>
    </span>
  );
}
