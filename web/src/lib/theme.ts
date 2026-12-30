/**
 * Light and dark appearance. The choice is kept in this browser only. Until the person chooses,
 * the device's own setting is followed. `public/theme-init.js` applies the same rule before the
 * page is drawn, so there is no flash of the wrong colours.
 */

export type Theme = "light" | "dark";

export const THEME_KEY = "patchpilot-theme";

function isTheme(value: unknown): value is Theme {
  return value === "light" || value === "dark";
}

/** What the person chose earlier, or null (also when the browser refuses storage). */
export function storedTheme(): Theme | null {
  try {
    const value = window.localStorage.getItem(THEME_KEY);
    return isTheme(value) ? value : null;
  } catch {
    return null;
  }
}

/** What the device prefers. */
export function systemTheme(): Theme {
  if (typeof window.matchMedia !== "function") return "light";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function initialTheme(): Theme {
  return storedTheme() ?? systemTheme();
}

export function saveTheme(theme: Theme): void {
  try {
    window.localStorage.setItem(THEME_KEY, theme);
  } catch {
    // A browser that refuses storage still gets the change for this visit.
  }
}

/** Switch the page to a theme: the `dark` class drives every colour, `color-scheme` the native controls. */
export function applyTheme(theme: Theme): void {
  const root = document.documentElement;
  root.classList.toggle("dark", theme === "dark");
  root.style.colorScheme = theme;
  document
    .querySelector('meta[name="theme-color"]')
    ?.setAttribute("content", theme === "dark" ? "#0f172a" : "#4f46e5");
}
