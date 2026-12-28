import { Link, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./auth/AuthContext";
import { ErrorBanner } from "./components/ErrorBanner";
import { UserMenu } from "./components/UserMenu";
import { HomePage } from "./pages/HomePage";
import { LoginPage } from "./pages/LoginPage";
import { RunPage } from "./pages/RunPage";

/** What the page shows, once it is known who (if anyone) is using it. */
function Content() {
  const { state, refresh } = useAuth();

  if (state.status === "loading") {
    return (
      <p role="status" className="text-sm text-slate-600">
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
            <Link className="font-medium text-blue-700" to="/">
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
      <div className="min-h-screen">
        <header className="border-b border-slate-200 bg-white">
          <div className="mx-auto flex max-w-4xl items-center justify-between gap-4 px-4 py-4">
            <Link to="/" className="text-lg font-semibold tracking-tight">
              Issue Solver
            </Link>
            <div className="flex items-center gap-4">
              <span className="hidden text-xs text-slate-500 sm:inline">
                AI agent that proposes fixes. You approve.
              </span>
              <UserMenu />
            </div>
          </div>
        </header>
        <main className="mx-auto max-w-4xl px-4 py-8">
          <Content />
        </main>
      </div>
    </AuthProvider>
  );
}
