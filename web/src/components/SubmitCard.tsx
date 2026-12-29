import { useId, useRef, useState, type ChangeEvent, type FormEvent, type ReactNode } from "react";
import { ApiError, createRun } from "../api/client";
import {
  CUSTOM_ID,
  OTHER_STACKS,
  PRESETS,
  findPreset,
  matchPreset,
  presetFields,
} from "../lib/presets";
import {
  EMPTY_FORM,
  buildRequest,
  parseIssueLink,
  validate,
  type FormErrors,
  type FormValues,
} from "../lib/validation";
import { ErrorBanner } from "./ErrorBanner";
import { Icon } from "./Icon";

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
  "mt-1.5 block w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm shadow-sm " +
  "transition placeholder:text-slate-400 hover:border-slate-400 focus:border-indigo-500 focus:outline-none " +
  "focus:ring-4 focus:ring-indigo-100 aria-[invalid=true]:border-red-400 aria-[invalid=true]:focus:ring-red-100";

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
      <p id={describedBy} className={`mt-1.5 text-xs ${error ? "text-red-600" : "text-slate-500"}`}>
        {error ?? hint ?? ""}
      </p>
    </div>
  );
}

/**
 * The dropdown that answers "what do I put in these three fields for my kind of repository?".
 * It only ever fills in the three testing fields, and it follows them: edit one by hand and the
 * dropdown says so, instead of claiming a preset that no longer matches.
 */
function ProjectGuide({
  values,
  onPick,
}: {
  values: FormValues;
  onPick: (fields: ReturnType<typeof presetFields>) => void;
}) {
  const selectId = useId();
  const current = matchPreset(values);
  const selected = current?.id ?? CUSTOM_ID;

  function change(event: ChangeEvent<HTMLSelectElement>) {
    const preset = findPreset(event.target.value);
    if (preset) onPick(presetFields(preset));
  }

  return (
    <div className="sm:col-span-2">
      <label htmlFor={selectId} className="block text-sm font-medium text-slate-700">
        What kind of project is it?
      </label>
      <div className="relative">
        <select
          id={selectId}
          value={selected}
          onChange={change}
          aria-describedby={`${selectId}-help`}
          className={`${INPUT} appearance-none pr-10`}
        >
          {PRESETS.map((preset) => (
            <option key={preset.id} value={preset.id}>
              {preset.label}
            </option>
          ))}
          {!current && <option value={CUSTOM_ID}>Custom (you changed the fields below)</option>}
        </select>
        <Icon
          name="chevronDown"
          className="pointer-events-none absolute right-3 top-1/2 mt-0.5 h-4 w-4 -translate-y-1/2 text-slate-500"
        />
      </div>

      <div
        id={`${selectId}-help`}
        aria-live="polite"
        className="mt-3 rounded-xl border border-indigo-100 bg-indigo-50/60 p-4 text-sm text-slate-700"
      >
        {current ? (
          <>
            <p className="flex items-start gap-2">
              <Icon name="info" className="mt-0.5 h-4 w-4 shrink-0 text-indigo-600" />
              <span>{current.when}</span>
            </p>
            {current.needs.length > 0 && (
              <div className="mt-3">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  The server needs
                </p>
                <ul className="mt-1 list-disc space-y-1 pl-5 text-xs text-slate-600">
                  {current.needs.map((need) => (
                    <li key={need}>{need}</li>
                  ))}
                </ul>
              </div>
            )}
            {current.needs.length === 0 && (
              <p className="mt-2 text-xs text-slate-500">Works with the standard setup. Nothing to turn on.</p>
            )}
            {current.caution && (
              <p className="mt-3 flex items-start gap-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900 ring-1 ring-inset ring-amber-200">
                <Icon name="alert" className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{current.caution}</span>
              </p>
            )}
          </>
        ) : (
          <p className="flex items-start gap-2">
            <Icon name="info" className="mt-0.5 h-4 w-4 shrink-0 text-indigo-600" />
            <span>
              You are using your own values. Pick a project type above to fill the three fields again, or
              keep editing them below.
            </span>
          </p>
        )}
      </div>

      <details className="group mt-3 rounded-xl border border-slate-200 bg-white text-sm">
        <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-2.5 font-medium text-slate-700 hover:text-indigo-700">
          <Icon name="code" className="h-4 w-4 text-slate-500" />
          Using another language?
          <Icon name="chevronDown" className="ml-auto h-4 w-4 text-slate-400 transition group-open:rotate-180" />
        </summary>
        <div className="border-t border-slate-100 px-4 py-3 text-xs text-slate-600">
          <p>
            These are common starting points. They have <strong>not been tested</strong> with this app, so
            treat them as a guide and expect to adjust them. The tests run with no internet, so the
            dependencies must be downloaded into the repository folder first (the setup command). The
            server also has to allow the image you name.
          </p>
          <ul className="mt-3 space-y-2">
            {OTHER_STACKS.map((stack) => (
              <li key={stack.name} className="rounded-lg bg-slate-50 p-3">
                <p className="font-semibold text-slate-800">{stack.name}</p>
                {stack.note ? (
                  <p className="mt-0.5">{stack.note}</p>
                ) : (
                  <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
                    <dt className="text-slate-500">Image</dt>
                    <dd>
                      <code className="rounded bg-white px-1 py-0.5 ring-1 ring-inset ring-slate-200">{stack.image}</code>
                    </dd>
                    <dt className="text-slate-500">Test command</dt>
                    <dd>
                      <code className="rounded bg-white px-1 py-0.5 ring-1 ring-inset ring-slate-200">{stack.test}</code>
                    </dd>
                    <dt className="text-slate-500">Setup</dt>
                    <dd>{stack.setup}</dd>
                  </dl>
                )}
              </li>
            ))}
          </ul>
        </div>
      </details>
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

  function pickPreset(fields: ReturnType<typeof presetFields>) {
    setValues((current) => ({ ...current, ...fields }));
    setErrors((current) => ({
      ...current,
      testCommand: undefined,
      sandboxImage: undefined,
      setupCommand: undefined,
    }));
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
      className="animate-fade-up rounded-2xl border border-slate-200/80 bg-white p-6 shadow-card sm:p-8"
    >
      <div className="flex items-start gap-4">
        <span
          aria-hidden="true"
          className="hidden h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600 ring-1 ring-inset ring-indigo-100 sm:flex"
        >
          <Icon name="sparkle" className="h-5 w-5" />
        </span>
        <div>
          <h2 className="text-xl font-semibold tracking-tight text-slate-900">Solve a GitHub issue</h2>
          <p className="mt-1 text-sm leading-relaxed text-slate-600">
            The agent reads the issue, proposes a fix, tests it in a sandbox and waits for your approval
            before opening a pull request.
          </p>
        </div>
      </div>

      <div className="mt-6 grid gap-4 sm:grid-cols-[1fr_8rem]">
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

      <div className="mt-3">
        <button
          type="button"
          aria-expanded={advanced}
          aria-controls="advanced-options"
          onClick={() => setAdvanced((open) => !open)}
          className="inline-flex items-center gap-1.5 rounded-md py-1 text-sm font-medium text-indigo-700 transition hover:text-indigo-900 focus:outline-none focus-visible:ring-4 focus-visible:ring-indigo-100"
        >
          <Icon name="chevronDown" className={`h-4 w-4 transition ${advanced ? "rotate-180" : "-rotate-90"}`} />
          {advanced ? "Hide advanced options" : "Advanced options"}
        </button>
      </div>

      {advanced && (
        <div
          id="advanced-options"
          className="animate-fade-up mt-3 grid gap-4 rounded-xl border border-slate-200 bg-slate-50/70 p-5 sm:grid-cols-2"
        >
          <ProjectGuide values={values} onPick={pickPreset} />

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

      <div className="mt-6 flex flex-wrap items-center gap-3">
        <button
          type="submit"
          disabled={submitting}
          className="group inline-flex items-center gap-2 rounded-lg bg-linear-to-r from-indigo-600 to-violet-600 px-5 py-2.5 text-sm font-semibold text-white shadow-md shadow-indigo-500/20 transition hover:-translate-y-px hover:shadow-lg hover:shadow-indigo-500/30 focus:outline-none focus-visible:ring-4 focus-visible:ring-indigo-200 active:translate-y-0 disabled:cursor-not-allowed disabled:from-indigo-300 disabled:to-violet-300 disabled:shadow-none disabled:hover:translate-y-0"
        >
          {submitting ? "Starting…" : "Solve Issue"}
          {!submitting && <Icon name="arrowRight" className="h-4 w-4 transition group-hover:translate-x-0.5" />}
        </button>
        {submitting && <span className="text-sm text-slate-500">Sending to the agent…</span>}
        {!submitting && (
          <span className="inline-flex items-center gap-1.5 text-xs text-slate-500">
            <Icon name="shield" className="h-3.5 w-3.5 text-emerald-600" />
            Nothing is pushed until you approve it.
          </span>
        )}
      </div>
    </form>
  );
}
