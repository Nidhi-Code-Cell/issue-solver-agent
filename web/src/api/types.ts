/** Shapes of the Issue Solver API (see API_CONTRACTS.md). */

export type RunStatus =
  | "queued"
  | "running"
  | "awaiting_approval"
  | "completed"
  | "rejected"
  | "failed"
  | "cancelled";

export interface RunSummary {
  run_id: string;
  repo_url: string;
  issue_number: number;
  issue_title: string | null;
  /** Kept as a plain string so a status added by a newer server does not break the page. */
  status: string;
  retry_count: number;
  pr_url: string | null;
  created_at: string;
  updated_at: string;
}

export interface RunList {
  items: RunSummary[];
  total: number;
}

export interface RunDetail {
  run_id: string;
  repo_url: string;
  issue_number: number;
  issue_title: string | null;
  status: string;
  root_cause: string | null;
  implementation_plan: string | null;
  diff_patch: string | null;
  test_passed: boolean | null;
  test_output: string | null;
  sandbox_image: string | null;
  setup_command: string | null;
  retry_count: number;
  max_retries: number;
  branch_name: string | null;
  pr_url: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface CreateRunRequest {
  repo_url: string;
  issue_number: number;
  max_retries?: number;
  test_command?: string;
  sandbox_image?: string;
  setup_command?: string;
}

export interface RunCreated {
  run_id: string;
  status: string;
  repo_url: string;
  issue_number: number;
  created_at: string;
}

/** One line of the run's audit log. */
export interface RunEvent {
  id: number;
  node_name: string;
  /** started, completed, failed, cancelled, interrupted, resumed (a newer server may add more). */
  event_type: string;
  message: string;
  created_at: string;
}

export interface RunEvents {
  run_id: string;
  events: RunEvent[];
}

export interface CancelResult {
  run_id: string;
  status: string;
}

/** A person's decision about a patch. */
export interface Decision {
  approved: boolean;
  reviewer: string;
  comment?: string;
}

/** The outcome of a decision: ``status`` says whether a pull request was opened. */
export interface DecisionResult {
  run_id: string;
  /** completed (pull request opened), rejected, failed or cancelled. */
  status: string;
  branch_name: string | null;
  pr_url: string | null;
  error_message: string | null;
}

/** The signed-in person, as the API describes them (never includes a token). */
export interface MeUser {
  login: string;
  name: string | null;
  avatar_url: string | null;
}

/**
 * ``GET /auth/me``. In ``local`` mode there is no login (``authenticated`` is true, ``user`` null).
 * In ``github`` mode ``authenticated`` says whether this browser has a session.
 */
export interface Me {
  mode: "local" | "github";
  authenticated: boolean;
  user: MeUser | null;
}
