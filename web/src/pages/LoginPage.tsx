import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { loginUrl } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { describeLoginError } from "../lib/loginError";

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
      className="mx-auto max-w-md rounded-xl border border-slate-200 bg-white p-8 text-center shadow-sm"
    >
      <h2 id="signin-heading" className="text-xl font-semibold tracking-tight">
        Sign in to continue
      </h2>
      <p className="mt-3 text-sm text-slate-600">
        Issue Solver opens pull requests with your own GitHub account, so it needs you to sign in first.
        It never merges anything for you.
      </p>

      {problem && (
        <div className="mt-5 text-left">
          <ErrorBanner message={problem} />
        </div>
      )}

      {/* A normal link, not a request: the API answers with a redirect to GitHub. */}
      <a
        href={loginUrl()}
        className="mt-6 inline-flex items-center justify-center rounded-md bg-slate-900 px-5 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-slate-800 focus:outline-none focus:ring-2 focus:ring-slate-400"
      >
        Sign in with GitHub
      </a>
      <p className="mt-4 text-xs text-slate-500">
        GitHub will ask you to approve access. You can sign out at any time.
      </p>
    </section>
  );
}
