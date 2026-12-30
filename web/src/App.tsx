import { Link, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./auth/AuthContext";
import { ErrorBanner } from "./components/ErrorBanner";
import { Icon } from "./components/Icon";
import { LogoMark, Wordmark } from "./components/Logo";
import { ThemeToggle } from "./components/ThemeToggle";
import { UserMenu } from "./components/UserMenu";
import { BRAND_NAME, BRAND_TAGLINE } from "./lib/brand";
import { HomePage } from "./pages/HomePage";
import { LoginPage } from "./pages/LoginPage";
import { RunPage } from "./pages/RunPage";

/** What the page shows, once it is known who (if anyone) is using it. */
function Content() {
  const { state, refresh } = useAuth();

  if (state.status === "loading") {
    return (
      <p role="status" className="flex items-center gap-3 text-sm text-slate-600">
        <span
          aria-hidden="true"
          className="h-4 w-4 animate-spin rounded-full border-2 border-indigo-500 border-t-transparent"
        />
        Checking sign-in…
      </p>
    );
  }
  // Not the same as signed out: if the server cannot be asked, signing in cannot work either.
  if (state.status === "unreachable") {
    return <ErrorBanner message={state.message} onRetry={refresh} />;
  }
  if (state.status === "signed_out") return <LoginPage />;

  return (
    <Routes>
      <Route path="/" element={<HomePage />} />
      <Route path="/runs/:runId" element={<RunPage />} />
      <Route
        path="*"
        element={
          <p className="text-sm text-slate-600">
            That page does not exist.{" "}
            <Link className="font-medium text-indigo-700 hover:text-indigo-900" to="/">
              Go to all runs
            </Link>
          </p>
        }
      />
    </Routes>
  );
}

export function App() {
  return (
    <AuthProvider>
      <div className="flex min-h-screen flex-col">
        <header className="sticky top-0 z-30 border-b border-slate-200/70 bg-white/80 backdrop-blur-md">
          <div className="mx-auto flex max-w-4xl items-center justify-between gap-4 px-4 py-3.5 sm:px-6">
            <Link
              to="/"
              className="group flex items-center gap-3 rounded-lg focus:outline-none focus-visible:ring-4 focus-visible:ring-indigo-100"
            >
              <LogoMark />
              <span className="flex flex-col leading-tight">
                <Wordmark className="text-lg" />
                <span className="hidden text-[11px] font-medium text-slate-500 sm:block">{BRAND_TAGLINE}</span>
              </span>
            </Link>
            <div className="flex items-center gap-3">
              <span className="hidden items-center gap-1.5 rounded-full bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-700 ring-1 ring-inset ring-emerald-100 md:inline-flex">
                <Icon name="shield" className="h-3.5 w-3.5" />
                You approve every change
              </span>
              <ThemeToggle />
              <UserMenu />
            </div>
          </div>
        </header>
        <main className="mx-auto w-full max-w-4xl flex-1 px-4 py-10 sm:px-6 sm:py-14">
          <Content />
        </main>
        <footer className="mt-6 border-t border-slate-200/70 py-8 text-center text-xs text-slate-500">
          <p className="inline-flex items-center gap-1.5">
            <Icon name="shield" className="h-3.5 w-3.5 text-emerald-600" />
            Nothing is pushed or merged until you approve it.
          </p>
          <p className="mt-1 text-slate-400">
            {BRAND_NAME} · {BRAND_TAGLINE}
          </p>
        </footer>
      </div>
    </AuthProvider>
  );
}
