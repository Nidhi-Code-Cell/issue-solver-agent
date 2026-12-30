import { useEffect, useState } from "react";
import { applyTheme, initialTheme, saveTheme, type Theme } from "../lib/theme";
import { Icon } from "./Icon";

/** A button that switches between the light and the dark look. */
export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(initialTheme);

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  const next: Theme = theme === "dark" ? "light" : "dark";
  return (
    <button
      type="button"
      onClick={() => {
        saveTheme(next);
        setTheme(next);
      }}
      aria-label={`Switch to ${next} mode`}
      title={`Switch to ${next} mode`}
      className="flex h-9 w-9 items-center justify-center rounded-full border border-slate-200 bg-white text-slate-600 shadow-sm transition hover:-translate-y-px hover:text-indigo-600 hover:shadow focus:outline-none focus-visible:ring-4 focus-visible:ring-indigo-100"
    >
      <Icon name={theme === "dark" ? "sun" : "moon"} className="h-[18px] w-[18px]" />
    </button>
  );
}
