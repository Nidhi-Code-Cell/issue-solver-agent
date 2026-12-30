import { useNavigate } from "react-router-dom";
import { HowItWorks } from "../components/HowItWorks";
import { RunHistory } from "../components/RunHistory";
import { RunStats } from "../components/RunStats";
import { SubmitCard } from "../components/SubmitCard";
import { useRuns } from "../hooks/useRuns";

export function HomePage() {
  const navigate = useNavigate();
  const { runs, total, loading, error, refresh } = useRuns();
  return (
    <div className="space-y-10 sm:space-y-14">
      <HowItWorks />
      <SubmitCard onCreated={(runId) => navigate(`/runs/${runId}`)} />
      {!loading && !error && <RunStats runs={runs} total={total} />}
      <RunHistory runs={runs} total={total} loading={loading} error={error} onRetry={refresh} />
    </div>
  );
}
