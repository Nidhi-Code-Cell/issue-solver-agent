import { useRef, useState, type ChangeEvent, type FormEvent, type ReactNode } from "react";
import { ApiError, createRun } from "../api/client";
import {
  EMPTY_FORM,
  buildRequest,
  parseIssueLink,
  validate,
  type FormErrors,
  type FormValues,
} from "../lib/validation";
import { ErrorBanner } from "./ErrorBanner";

interface Props {
  /** Called with the new run's id once the API accepted it. */
  onCreated: (runId: string) => void;
}

const FIELD_FOR_API_NAME: Record<string, keyof FormValues> = {
  repo_url: "repoUrl",
  issue_number: "issueNumber",
  max_retries: "maxRetries",
  test_command: "testCommand",
  sandbox_image: "sandboxImage",
  setup_command: "setupCommand",
};

const INPUT =
  "mt-1 block w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm shadow-sm " +
  "placeholder:text-slate-400 focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-200 " +
  "aria-[invalid=true]:border-red-400";

interface FieldProps {
  id: keyof FormValues;
  label: string;
  hint?: string;
  error?: string | undefined;
  children: (props: { id: string; "aria-invalid": boolean; "aria-describedby": string }) => ReactNode;
}

function Field({ id, label, hint, error, children }: FieldProps) {
  const describedBy = `${id}-help`;
  return (
    <div>
      <label htmlFor={id} className="block text-sm font-medium text-slate-700">
        {label}
      </label>
      {children({ id, "aria-invalid": Boolean(error), "aria-describedby": describedBy })}
      <p id={describedBy} className={`mt-1 text-xs ${error ? "text-red-600" : "text-slate-500"}`}>
        {error ?? hint ?? ""}
      </p>
    </div>
  );
}

export function SubmitCard({ onCreated }: Props) {
  const [values, setValues] = useState<FormValues>(EMPTY_FORM);
  const [errors, setErrors] = useState<FormErrors>({});
  const [advanced, setAdvanced] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);
  const inFlight = useRef(false); // state updates are async; this stops a fast double click

  function set(name: keyof FormValues) {
    return (event: ChangeEvent<HTMLInputElement>) => {
      const value = event.target.value;
      setValues((current) => ({ ...current, [name]: value }));
      setErrors((current) => ({ ...current, [name]: undefined }));
    };
  }

  function onRepoChange(event: ChangeEvent<HTMLInputElement>) {
    const pasted = parseIssueLink(event.target.value);
    if (pasted) {
      // An issue link carries both answers, so fill both fields.
      setValues((current) => ({ ...current, ...pasted }));
      setErrors((current) => ({ ...current, repoUrl: undefined, issueNumber: undefined }));
    } else {
      set("repoUrl")(event);
    }
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (inFlight.current) return;
    const found = validate(values);
    setErrors(found);
    setServerError(null);
    if (Object.keys(found).length > 0) {
      if (found.sandboxImage || found.setupCommand || found.testCommand || found.maxRetries) {
        setAdvanced(true); // do not hide the field that needs fixing
      }
      return;
    }

    inFlight.current = true;
    setSubmitting(true);
    try {
      const created = await createRun(buildRequest(values));
      onCreated(created.run_id);
    } catch (caught) {
      const error = caught instanceof ApiError ? caught : new ApiError("server", "Unexpected error.");
      const mapped: FormErrors = {};
      for (const [apiName, message] of Object.entries(error.fieldErrors)) {
        const field = FIELD_FOR_API_NAME[apiName];
        if (field) mapped[field] = message;
      }
      setErrors(mapped);
      if (Object.keys(mapped).some((name) => !["repoUrl", "issueNumber"].includes(name))) {
        setAdvanced(true);
      }
      // A message that is not tied to one field (for example "setup is disabled") goes in the banner.
      if (Object.keys(mapped).length === 0) setServerError(error.message);
    } finally {
      inFlight.current = false;
      setSubmitting(false);
    }
  }

  return (
    <form
      onSubmit={(event) => void onSubmit(event)}
      noValidate
      aria-label="Solve a GitHub issue"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <h2 className="text-lg font-semibold">Solve a GitHub issue</h2>
      <p className="mt-1 text-sm text-slate-600">
        The agent reads the issue, proposes a fix, tests it in a sandbox and waits for your approval
        before opening a pull request.
      </p>

      <div className="mt-5 grid gap-4 sm:grid-cols-[1fr_8rem]">
        <Field
          id="repoUrl"
          label="GitHub repository"
          hint="https://github.com/owner/repo, or paste a link to the issue itself."
          error={errors.repoUrl}
        >
          {(props) => (
            <input
              {...props}
              type="text"
              value={values.repoUrl}
              onChange={onRepoChange}
              placeholder="https://github.com/owner/repo"
              autoComplete="off"
              className={INPUT}
            />
          )}
        </Field>
        <Field id="issueNumber" label="Issue #" error={errors.issueNumber}>
          {(props) => (
            <input
              {...props}
              type="text"
              inputMode="numeric"
              value={values.issueNumber}
              onChange={set("issueNumber")}
              placeholder="42"
              autoComplete="off"
              className={INPUT}
            />
          )}
        </Field>
      </div>

      <div className="mt-2">
        <button
          type="button"
          aria-expanded={advanced}
          aria-controls="advanced-options"
          onClick={() => setAdvanced((open) => !open)}
          className="text-sm font-medium text-blue-700 hover:text-blue-900"
        >
          {advanced ? "▾ Hide advanced options" : "▸ Advanced options"}
        </button>
      </div>

      {advanced && (
        <div id="advanced-options" className="mt-3 grid gap-4 sm:grid-cols-2">
          <Field
            id="testCommand"
            label="Test command"
            hint="Runs in the sandbox to check the fix. Use echo ok if the repo has no tests."
            error={errors.testCommand}
          >
            {(props) => (
              <input {...props} type="text" value={values.testCommand} onChange={set("testCommand")} className={INPUT} />
            )}
          </Field>
          <Field
            id="maxRetries"
            label="Max retries"
            hint="Extra attempts after a failed test run (1 to 10)."
            error={errors.maxRetries}
          >
            {(props) => (
              <input {...props} type="text" inputMode="numeric" value={values.maxRetries} onChange={set("maxRetries")} className={INPUT} />
            )}
          </Field>
          <Field
            id="sandboxImage"
            label="Sandbox image (optional)"
            hint="Only for non-Python repos, e.g. node:20-slim. The server must allow it."
            error={errors.sandboxImage}
          >
            {(props) => (
              <input {...props} type="text" value={values.sandboxImage} onChange={set("sandboxImage")} placeholder="node:20-slim" className={INPUT} />
            )}
          </Field>
          <Field
            id="setupCommand"
            label="Setup command (optional)"
            hint="Installs dependencies once before the tests, e.g. npm install. Needs to be enabled on the server."
            error={errors.setupCommand}
          >
            {(props) => (
              <input {...props} type="text" value={values.setupCommand} onChange={set("setupCommand")} placeholder="npm install" className={INPUT} />
            )}
          </Field>
        </div>
      )}

      {serverError && (
        <div className="mt-4">
          <ErrorBanner message={serverError} />
        </div>
      )}

      <div className="mt-5 flex items-center gap-3">
        <button
          type="submit"
          disabled={submitting}
          className="rounded-md bg-blue-600 px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-blue-300 disabled:cursor-not-allowed disabled:bg-blue-300"
        >
          {submitting ? "Starting…" : "Solve Issue"}
        </button>
        {submitting && <span className="text-sm text-slate-500">Sending to the agent…</span>}
      </div>
    </form>
  );
}
