/** The app's mark: a check inside a rounded square, in the accent colours. Decoration only. */
export function LogoMark({ className = "h-9 w-9" }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={`inline-flex shrink-0 items-center justify-center rounded-xl bg-linear-to-br from-indigo-500 to-violet-600 text-white shadow-sm ring-1 ring-inset ring-white/20 ${className}`}
    >
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.6} strokeLinecap="round" strokeLinejoin="round" className="h-[58%] w-[58%]">
        <path d="M5 12.5l4.5 4.5L19 7" />
      </svg>
    </span>
  );
}
