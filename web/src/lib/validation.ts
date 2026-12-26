import type { CreateRunRequest } from "../api/types";

/** Raw text of the submit form. Everything is a string, as typed by the user. */
export interface FormValues {
  repoUrl: string;
  issueNumber: string;
  testCommand: string;
  maxRetries: string;
  sandboxImage: string;
  setupCommand: string;
}

export type FormErrors = Partial<Record<keyof FormValues, string>>;

export const DEFAULT_TEST_COMMAND = "pytest";
export const DEFAULT_MAX_RETRIES = "3";

export const EMPTY_FORM: FormValues = {
  repoUrl: "",
  issueNumber: "",
  testCommand: DEFAULT_TEST_COMMAND,
  maxRetries: DEFAULT_MAX_RETRIES,
  sandboxImage: "",
  setupCommand: "",
};

// Mirrors the server (api/schemas.py and github/client.py): the server stays the authority,
// this only saves a round trip and points at the field.
const REPO_PATTERN = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+?(?:\.git)?\/?$/;
const SHORTHAND_PATTERN = /^[\w.-]+\/[\w.-]+$/;
const ISSUE_URL_PATTERN = /^https:\/\/github\.com\/([\w.-]+)\/([\w.-]+)\/issues\/(\d+)\/?(?:[?#].*)?$/;
const IMAGE_PATTERN = /^[a-z0-9][a-z0-9._/:@-]{0,199}$/;
const MAX_ISSUE_NUMBER = 2_147_483_647;
const MAX_COMMAND_CHARS = 256;

/** ``owner/repo`` becomes a full GitHub URL; anything else is returned trimmed. */
export function normalizeRepo(input: string): string {
  const text = input.trim();
  return SHORTHAND_PATTERN.test(text) ? `https://github.com/${text}` : text;
}

/** If the user pasted an issue link, split it into the repository and the issue number. */
export function parseIssueLink(input: string): { repoUrl: string; issueNumber: string } | null {
  const match = ISSUE_URL_PATTERN.exec(input.trim());
  if (!match) return null;
  return { repoUrl: `https://github.com/${match[1]}/${match[2]}`, issueNumber: match[3] ?? "" };
}

function checkCommand(value: string, name: string): string | undefined {
  if (value.length > MAX_COMMAND_CHARS) return `${name} must be at most ${MAX_COMMAND_CHARS} characters.`;
  return undefined;
}

export function validate(values: FormValues): FormErrors {
  const errors: FormErrors = {};

  const repo = normalizeRepo(values.repoUrl);
  if (!repo) errors.repoUrl = "Enter the repository, for example https://github.com/owner/repo.";
  else if (!REPO_PATTERN.test(repo)) {
    errors.repoUrl = "Use a GitHub repository address like https://github.com/owner/repo.";
  }

  const issue = values.issueNumber.trim();
  if (!issue) errors.issueNumber = "Enter the issue number.";
  else if (!/^\d+$/.test(issue) || Number(issue) < 1 || Number(issue) > MAX_ISSUE_NUMBER) {
    errors.issueNumber = "The issue number must be a whole number of 1 or more.";
  }

  const retries = values.maxRetries.trim();
  if (retries && (!/^\d+$/.test(retries) || Number(retries) < 1 || Number(retries) > 10)) {
    errors.maxRetries = "Retries must be a whole number from 1 to 10.";
  }

  const testError = checkCommand(values.testCommand, "The test command");
  if (testError) errors.testCommand = testError;
  const setupError = checkCommand(values.setupCommand, "The setup command");
  if (setupError) errors.setupCommand = setupError;

  const image = values.sandboxImage.trim();
  if (image && !IMAGE_PATTERN.test(image)) {
    errors.sandboxImage = "That does not look like a Docker image name, e.g. node:20-slim.";
  }
  return errors;
}

/** The API request for a valid form. Blank optional fields are left out, so server defaults apply. */
export function buildRequest(values: FormValues): CreateRunRequest {
  const request: CreateRunRequest = {
    repo_url: normalizeRepo(values.repoUrl),
    issue_number: Number(values.issueNumber.trim()),
  };
  const retries = values.maxRetries.trim();
  if (retries && retries !== DEFAULT_MAX_RETRIES) request.max_retries = Number(retries);
  const testCommand = values.testCommand.trim();
  if (testCommand && testCommand !== DEFAULT_TEST_COMMAND) request.test_command = testCommand;
  const image = values.sandboxImage.trim();
  if (image) request.sandbox_image = image;
  const setup = values.setupCommand.trim();
  if (setup) request.setup_command = setup;
  return request;
}

/** Short ``owner/repo`` for a GitHub URL, for lists. */
export function shortRepo(repoUrl: string): string {
  return repoUrl.replace(/^https:\/\/github\.com\//, "").replace(/\.git$/, "").replace(/\/$/, "");
}
