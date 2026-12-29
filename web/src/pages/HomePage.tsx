import { useNavigate } from "react-router-dom";
import { HowItWorks } from "../components/HowItWorks";
import { RunHistory } from "../components/RunHistory";
import { SubmitCard } from "../components/SubmitCard";
import { useRuns } from "../hooks/useRuns";

export function HomePage() {
  const navigate = useNavigate();
  const { runs, total, loading, error, refresh } = useRuns();
  return (
    <div className="space-y-8">
      <HowItWorks />
      <SubmitCard onCreated={(runId) => navigate(`/runs/${runId}`)} />
      <RunHistory runs={runs} total={total} loading={loading} error={error} onRetry={refresh} />
    </div>
  );
}
