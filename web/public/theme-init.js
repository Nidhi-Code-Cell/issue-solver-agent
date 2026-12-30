/* Runs before the page is drawn so the chosen (or device) theme shows from the first frame.
   Kept in sync with src/lib/theme.ts. It is a separate file because the page's
   Content-Security-Policy only allows scripts from the app itself. */
/* global window, document */
(function () {
  try {
    var saved = window.localStorage.getItem("patchpilot-theme");
    var dark =
      saved === "dark" ||
      (saved !== "light" && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
    if (dark) {
      document.documentElement.classList.add("dark");
      document.documentElement.style.colorScheme = "dark";
    }
  } catch {
    /* storage or matchMedia unavailable: stay light */
  }
})();
