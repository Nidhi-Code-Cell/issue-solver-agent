/**
 * The few icons the app uses, drawn inline. They are decoration: each one is hidden from screen
 * readers, and the words next to it say the same thing. Nothing is fetched from anywhere.
 */

const PATHS = {
  check: "M5 12.5l4.5 4.5L19 7",
  x: "M6 6l12 12M18 6L6 18",
  alert:
    "M12 9v4m0 4h.01M10.3 3.9L2.4 17.5A2 2 0 004.1 20.5h15.8a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z",
  clock: "M12 7v5l3 2m6-2a9 9 0 11-18 0 9 9 0 0118 0z",
  search: "M21 21l-4.3-4.3M17 10.5a6.5 6.5 0 11-13 0 6.5 6.5 0 0113 0z",
  flask: "M9 3h6M10 3v6L4.6 19a1.6 1.6 0 001.4 2.4h12A1.6 1.6 0 0019.4 19L14 9V3",
  sparkle: "M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z",
  shield: "M12 3l8 3v6c0 4.5-3.2 8.3-8 9-4.8-.7-8-4.5-8-9V6l8-3zm-3 9l2 2 4-4",
  pullRequest:
    "M6 3v12m0 0a3 3 0 100 6 3 3 0 000-6zm12 0a3 3 0 100 6 3 3 0 000-6zm0 0V9a3 3 0 00-3-3h-3m0 0l2-2m-2 2l2 2",
  arrowRight: "M5 12h14m-6-6l6 6-6 6",
  chevronDown: "M6 9l6 6 6-6",
  inbox: "M3 13h5l1.5 3h5L16 13h5M5 13l2-8h10l2 8v6H5v-6z",
  bolt: "M13 2L4 14h7l-1 8 9-12h-7l1-8z",
  info: "M12 8h.01M11 12h1v5h1m8-5a9 9 0 11-18 0 9 9 0 0118 0z",
  code: "M8 8l-4 4 4 4m8-8l4 4-4 4m-3-10l-2 12",
  eye: "M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7zm10 3a3 3 0 100-6 3 3 0 000 6z",
  sun: "M12 3v2m0 14v2M5.6 5.6L7 7m10 10l1.4 1.4M3 12h2m14 0h2M5.6 18.4L7 17M17 7l1.4-1.4M16 12a4 4 0 11-8 0 4 4 0 018 0z",
  moon: "M20.5 14.2A8.5 8.5 0 119.8 3.5a7 7 0 0010.7 10.7z",
  chart: "M4 20V10m6 10V4m6 16v-7m5 7H3",
  lock: "M7 11V8a5 5 0 0110 0v3M6 11h12v9H6v-9z",
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name, className = "h-4 w-4" }: { name: IconName; className?: string }) {
  return (
    <svg
      aria-hidden="true"
      focusable="false"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.9}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
    >
      <path d={PATHS[name]} />
    </svg>
  );
}

/** GitHub's own mark, which is a filled shape and so not part of the line icons above. */
export function GitHubMark({ className = "h-5 w-5" }: { className?: string }) {
  return (
    <svg aria-hidden="true" focusable="false" viewBox="0 0 16 16" fill="currentColor" className={className}>
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" />
    </svg>
  );
}
