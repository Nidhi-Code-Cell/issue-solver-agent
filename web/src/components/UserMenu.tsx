import { useEffect, useId, useRef, useState } from "react";
import { ApiError } from "../api/client";
import type { MeUser } from "../api/types";
import { useAuth } from "../auth/AuthContext";

/** Only GitHub's own picture host is trusted to supply an image. Anything else gets the initial. */
export function safeAvatarUrl(url: string | null): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    const host = parsed.hostname;
    const ok = host === "githubusercontent.com" || host.endsWith(".githubusercontent.com");
    return parsed.protocol === "https:" && ok ? parsed.href : null;
  } catch {
    return null;
  }
}

function Avatar({ user }: { user: MeUser }) {
  const src = safeAvatarUrl(user.avatar_url);
  if (src) {
    // Empty alt: the name next to it already says who this is.
    return (
      <img
        src={src}
        alt=""
        referrerPolicy="no-referrer"
        className="h-7 w-7 rounded-full border border-slate-200 bg-slate-100"
      />
    );
  }
  return (
    <span
      aria-hidden="true"
      className="flex h-7 w-7 items-center justify-center rounded-full bg-slate-200 text-xs font-semibold uppercase text-slate-700"
    >
      {user.login.slice(0, 1)}
    </span>
  );
}

/** The signed-in person, with a way to sign out. Renders nothing unless sign-in is in use. */
export function UserMenu() {
  const { state, signOut } = useAuth();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const panelId = useId();

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: MouseEvent) {
      if (root.current && !root.current.contains(event.target as Node)) setOpen(false);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        toggle.current?.focus();
      }
    }
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  if (state.status !== "signed_in") return null;
  const { user } = state;

  async function leave() {
    if (busy) return;
    setBusy(true);
    setProblem(null);
    try {
      await signOut();
    } catch (caught) {
      setProblem(caught instanceof ApiError ? caught.message : "Could not sign out. Try again.");
      setBusy(false);
    }
  }

  return (
    <div ref={root} className="relative">
      <button
        ref={toggle}
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        aria-label={`Account menu for ${user.login}`}
        onClick={() => setOpen((current) => !current)}
        className="flex items-center gap-2 rounded-full border border-slate-200 bg-white py-1 pl-1 pr-3 text-sm font-medium text-slate-800 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-blue-200"
      >
        <Avatar user={user} />
        <span>{user.login}</span>
      </button>

      {open && (
        <div
          id={panelId}
          role="region"
          aria-label="Account"
          className="absolute right-0 z-20 mt-2 w-64 rounded-lg border border-slate-200 bg-white p-4 shadow-lg"
        >
          <p className="text-sm font-semibold text-slate-900">{user.name ?? user.login}</p>
          <p className="text-xs text-slate-500">@{user.login}</p>
          <p className="mt-3 text-xs text-slate-600">
            Pull requests are opened with this GitHub account.
          </p>
          {problem && (
            <p role="alert" className="mt-3 text-xs text-red-700">
              {problem}
            </p>
          )}
          <button
            type="button"
            disabled={busy}
            onClick={() => void leave()}
            className="mt-4 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {busy ? "Signing out…" : "Sign out"}
          </button>
        </div>
      )}
    </div>
  );
}
