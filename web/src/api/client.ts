import type {
  CancelResult,
  CreateRunRequest,
  Decision,
  DecisionResult,
  Me,
  RunCreated,
  RunDetail,
  RunEvents,
  RunList,
} from "./types";

/**
 * "localhost", not "127.0.0.1": with sign-in on, the session cookie belongs to the host the API is
 * reached by, and a browser treats the two names as different sites and would not send it.
 */
export const DEFAULT_API_BASE_URL = "http://localhost:8000";

export function apiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_BASE_URL as string | undefined;
  return (configured?.trim() || DEFAULT_API_BASE_URL).replace(/\/+$/, "");
}

export type ApiErrorKind =
  | "network"
  | "validation"
  | "not_found"
  | "conflict"
  | "unauthorized"
  | "rate_limited"
  | "too_large"
  | "server";

/** Everything that can go wrong talking to the API, in one type the screens can show. */
export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status: number | null;
  /** Problems the API tied to one request field, e.g. ``{ repo_url: "..." }``. */
  readonly fieldErrors: Record<string, string>;
  /** For ``rate_limited``: whole seconds the server asked us to wait, when it said. */
  retryAfterSeconds: number | null = null;

  constructor(
    kind: ApiErrorKind,
    message: string,
    status: number | null = null,
    fieldErrors: Record<string, string> = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.kind = kind;
    this.status = status;
    this.fieldErrors = fieldErrors;
  }
}

interface ValidationItem {
  loc?: unknown[];
  msg?: unknown;
}

function cleanValidationMessage(message: string): string {
  return message.replace(/^Value error, /, "");
}

function describeValidation(detail: unknown): { message: string; fields: Record<string, string> } {
  if (typeof detail === "string") return { message: detail, fields: {} };
  if (!Array.isArray(detail) || detail.length === 0) {
    return { message: "The server rejected the request.", fields: {} };
  }
  const fields: Record<string, string> = {};
  const lines: string[] = [];
  for (const item of detail as ValidationItem[]) {
    const text = cleanValidationMessage(typeof item.msg === "string" ? item.msg : "Invalid value");
    const field = Array.isArray(item.loc) ? item.loc[item.loc.length - 1] : undefined;
    if (typeof field === "string" && field !== "body" && !(field in fields)) {
      fields[field] = text;
    }
    lines.push(typeof field === "string" ? `${field}: ${text}` : text);
  }
  return { message: lines.join("; "), fields };
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

/** The ``Retry-After`` header as whole seconds, or ``null`` if it is absent or not a plain number. */
function retryAfterSeconds(response: Response): number | null {
  const raw = response.headers.get("Retry-After");
  if (raw === null || !/^\d{1,7}$/.test(raw.trim())) return null;
  return Number.parseInt(raw, 10);
}

function detailText(body: unknown): string | null {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
  }
  return null;
}

type UnauthorizedListener = () => void;
const unauthorizedListeners = new Set<UnauthorizedListener>();

/**
 * Be told whenever the API says the user is not signed in (for example the session expired while
 * a page was open). Returns a function that stops listening.
 */
export function onUnauthorized(listener: UnauthorizedListener): () => void {
  unauthorizedListeners.add(listener);
  return () => {
    unauthorizedListeners.delete(listener);
  };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${apiBaseUrl()}${path}`, {
      // Send the session cookie to the API (a different origin than this page).
      credentials: "include",
      ...init,
      headers: { Accept: "application/json", ...(init?.headers ?? {}) },
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(
      "network",
      `Cannot reach the Issue Solver API at ${apiBaseUrl()}. Is the server running?`,
    );
  }

  const body = await readJson(response);
  if (response.ok) return body as T;

  const detail = detailText(body);
  switch (response.status) {
    case 401:
      unauthorizedListeners.forEach((listener) => listener());
      throw new ApiError("unauthorized", "You are not signed in. Sign in to continue.", 401);
    case 404:
      throw new ApiError("not_found", detail ?? "Not found.", 404);
    case 413:
      throw new ApiError("too_large", detail ?? "That request is too large for the server.", 413);
    case 429: {
      const error = new ApiError(
        "rate_limited",
        detail ?? "Too many requests. Please wait a moment and try again.",
        429,
      );
      error.retryAfterSeconds = retryAfterSeconds(response);
      throw error;
    }
    case 409:
      throw new ApiError("conflict", detail ?? "That action is not possible right now.", 409);
    case 422: {
      const { message, fields } = describeValidation(
        body && typeof body === "object" ? (body as { detail?: unknown }).detail : undefined,
      );
      throw new ApiError("validation", message, 422, fields);
    }
    default:
      throw new ApiError(
        "server",
        detail ?? `The server returned an error (${response.status}). Try again in a moment.`,
        response.status,
      );
  }
}

export function listRuns(
  options: { limit?: number; offset?: number; signal?: AbortSignal } = {},
): Promise<RunList> {
  const query = new URLSearchParams({
    limit: String(options.limit ?? 50),
    offset: String(options.offset ?? 0),
  });
  return request<RunList>(`/api/v1/runs?${query}`, { signal: options.signal });
}

export function createRun(body: CreateRunRequest): Promise<RunCreated> {
  return request<RunCreated>("/api/v1/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function getRun(runId: string, signal?: AbortSignal): Promise<RunDetail> {
  return request<RunDetail>(`/api/v1/runs/${encodeURIComponent(runId)}`, { signal });
}

export function getEvents(runId: string, signal?: AbortSignal): Promise<RunEvents> {
  return request<RunEvents>(`/api/v1/runs/${encodeURIComponent(runId)}/events`, { signal });
}

/** Stop a run that is queued or running. A run waiting for approval must be rejected instead. */
export function cancelRun(runId: string): Promise<CancelResult> {
  return request<CancelResult>(`/api/v1/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" });
}

/**
 * Approve or reject the patch of a run that is waiting. The server answers only once the decision
 * has been applied, so an approval returns after the branch is pushed and the pull request opened.
 */
export function decideRun(runId: string, decision: Decision): Promise<DecisionResult> {
  return request<DecisionResult>(`/api/v1/runs/${encodeURIComponent(runId)}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(decision),
  });
}

/** Who is signed in. Answers (never an error) in both modes; ``authenticated`` says what to show. */
export function getMe(signal?: AbortSignal): Promise<Me> {
  return request<Me>("/auth/me", { signal });
}

/** End this browser's session on the server. */
export function signOut(): Promise<{ signed_out: boolean }> {
  return request<{ signed_out: boolean }>("/auth/logout", { method: "POST" });
}

/**
 * Where "Sign in with GitHub" goes. It must be a full-page navigation: the API answers with a
 * redirect to GitHub, which a background request could not follow on the user's behalf.
 */
export function loginUrl(): string {
  return `${apiBaseUrl()}/auth/login`;
}
