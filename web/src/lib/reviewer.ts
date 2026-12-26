const KEY = "issueSolver.reviewer";

export const MAX_REVIEWER_CHARS = 128;
export const MAX_COMMENT_CHARS = 2000;

/** The name used for the last decision, so the user does not retype it. Never throws. */
export function loadReviewer(): string {
  try {
    return window.localStorage.getItem(KEY) ?? "";
  } catch {
    return ""; // storage can be blocked (private mode, policy)
  }
}

export function saveReviewer(name: string): void {
  try {
    window.localStorage.setItem(KEY, name);
  } catch {
    // Not remembering the name is fine.
  }
}

export interface DecisionErrors {
  reviewer?: string;
  comment?: string;
}

/** The same limits the API enforces, so a mistake is shown next to its field. */
export function validateDecision(reviewer: string, comment: string): DecisionErrors {
  const errors: DecisionErrors = {};
  const name = reviewer.trim();
  if (!name) errors.reviewer = "Enter your name. It is recorded with your decision.";
  else if (name.length > MAX_REVIEWER_CHARS) errors.reviewer = `Use at most ${MAX_REVIEWER_CHARS} characters.`;
  if (comment.trim().length > MAX_COMMENT_CHARS) errors.comment = `Use at most ${MAX_COMMENT_CHARS} characters.`;
  return errors;
}
