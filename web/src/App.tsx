import { Link, Route, Routes } from "react-router-dom";
import { HomePage } from "./pages/HomePage";
import { RunPage } from "./pages/RunPage";

export function App() {
  return (
    <div className="min-h-screen">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-4xl items-center justify-between px-4 py-4">
          <Link to="/" className="text-lg font-semibold tracking-tight">
            Issue Solver
          </Link>
          <span className="text-xs text-slate-500">AI agent that proposes fixes. You approve.</span>
        </div>
      </header>
      <main className="mx-auto max-w-4xl px-4 py-8">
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
      </main>
    </div>
  );
}
