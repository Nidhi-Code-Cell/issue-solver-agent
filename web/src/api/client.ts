import type {
  CancelResult,
  CreateRunRequest,
  Decision,
  DecisionResult,
  RunCreated,
  RunDetail,
  RunEvents,
  RunList,
} from "./types";

export const DEFAULT_API_BASE_URL = "http://127.0.0.1:8000";

export function apiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_BASE_URL as string | undefined;
  return (configured?.trim() || DEFAULT_API_BASE_URL).replace(/\/+$/, "");
}

export type ApiErrorKind = "network" | "validation" | "not_found" | "conflict" | "server";

/** Everything that can go wrong talking to the API, in one type the screens can show. */
export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status: number | null;
  /** Problems the API tied to one request field, e.g. ``{ repo_url: "..." }``. */
  readonly fieldErrors: Record<string, string>;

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

function detailText(body: unknown): string | null {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
  }
  return null;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${apiBaseUrl()}${path}`, {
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
    case 404:
      throw new ApiError("not_found", detail ?? "Not found.", 404);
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
