import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { loginUrl } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { GitHubMark, Icon, type IconName } from "../components/Icon";
import { LogoMark } from "../components/Logo";
import { describeLoginError } from "../lib/loginError";
import { BRAND_NAME, BRAND_TAGLINE } from "../lib/brand";

const POINTS: { icon: IconName; text: string }[] = [
  { icon: "search", text: "Reads the GitHub issue and your code" },
  { icon: "flask", text: "Tests its fix in an isolated sandbox" },
  { icon: "shield", text: "Waits for your approval before anything is pushed" },
];

/** Shown instead of the app when the server needs sign-in and this browser has no session. */
export function LoginPage() {
  const [params, setParams] = useSearchParams();
  // Read once. The code is then taken out of the address bar so a refresh does not repeat it.
  const [problem] = useState(() => describeLoginError(params.get("login_error")));

  useEffect(() => {
    if (!params.has("login_error")) return;
    const rest = new URLSearchParams(params);
    rest.delete("login_error");
    setParams(rest, { replace: true });
  }, [params, setParams]);

  return (
    <section
      aria-labelledby="signin-heading"
      className="animate-fade-up mx-auto max-w-md rounded-2xl border border-slate-200/80 bg-white p-8 text-center shadow-card sm:p-10"
    >
      <LogoMark className="mx-auto h-14 w-14" />
      <p className="mt-4 text-xs font-semibold uppercase tracking-widest text-indigo-600">{BRAND_NAME}</p>
      <h2 id="signin-heading" className="mt-1 text-2xl font-semibold tracking-tight text-slate-900">
        Sign in to continue
      </h2>
      <p className="mt-1 text-xs text-slate-400">{BRAND_TAGLINE}</p>
      <p className="mt-3 text-sm leading-relaxed text-slate-600">
        {BRAND_NAME} opens pull requests with your own GitHub account, so it needs you to sign in first.
        It never merges anything for you.
      </p>

      <ul className="mx-auto mt-6 max-w-xs space-y-2.5 text-left text-sm text-slate-700">
        {POINTS.map((point) => (
          <li key={point.text} className="flex items-start gap-3">
            <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-indigo-50 text-indigo-600">
              <Icon name={point.icon} className="h-3.5 w-3.5" />
            </span>
            {point.text}
          </li>
        ))}
      </ul>

      {problem && (
        <div className="mt-6 text-left">
          <ErrorBanner message={problem} />
        </div>
      )}

      {/* A normal link, not a request: the API answers with a redirect to GitHub. */}
      <a
        href={loginUrl()}
        className="mt-8 inline-flex w-full items-center justify-center gap-2.5 rounded-lg bg-linear-to-r from-indigo-600 to-violet-600 px-5 py-3 text-sm font-semibold text-white shadow-md shadow-indigo-500/30 transition hover:-translate-y-px hover:shadow-lg focus:outline-none focus-visible:ring-4 focus-visible:ring-indigo-200 active:translate-y-0"
      >
        <GitHubMark />
        Sign in with GitHub
      </a>
      <p className="mt-4 text-xs text-slate-500">
        GitHub will ask you to approve access. You can sign out at any time.
      </p>
    </section>
  );
}
