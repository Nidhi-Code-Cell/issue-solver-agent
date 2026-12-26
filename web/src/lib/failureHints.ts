const HINTS: Array<[RegExp, string]> = [
  [
    /is a pull request, not an issue/i,
    "That number belongs to a pull request. Use the number of an issue.",
  ],
  [
    /fetch_issue failed.*HTTP 404|GitHub request failed.*HTTP 404/i,
    "GitHub could not find that issue. Check the repository and the issue number, and that your GitHub token has access to the repository (Contents, Issues and Pull requests).",
  ],
  [
    /HTTP 401|HTTP 403|Bad credentials/i,
    "GitHub refused the request. The server's GitHub token may be missing, expired or without permission for this repository.",
  ],
  [
    /GITHUB_TOKEN is not set/i,
    "The server has no GitHub token. Add GITHUB_TOKEN to the .env file and restart the API.",
  ],
  [
    /did not identify any existing file/i,
    "The agent could not tell which file to change. Name the files or functions in the issue and run it again.",
  ],
  [
    /None of the candidate files can be edited/i,
    "The files the agent chose cannot be edited (missing, over 100 KB or not text). Name the right file in the issue.",
  ],
  [
    /dependency install failed|setup command/i,
    "The setup command failed. Check the command, and that the dependencies can be installed without extra system packages.",
  ],
  [
    /image .* not found|not allowed/i,
    "The sandbox image is not available. Pull it with docker pull, and list it in ALLOWED_SANDBOX_IMAGES on the server.",
  ],
  [
    /Tests still failing/i,
    "The agent could not make the tests pass. Check that the test command works for this repository, or make the issue more specific.",
  ],
  [
    /timed out/i,
    "Something ran for too long and was stopped. The server's time limit may be too short for this repository.",
  ],
  [
    /LLM|API key|rate limit|quota/i,
    "The AI model could not answer. Check the model settings and key on the server, then try again.",
  ],
];

/** A plain-words suggestion for a failure message, or null when there is nothing useful to add. */
export function explainFailure(message: string | null): string | null {
  if (!message) return null;
  for (const [pattern, hint] of HINTS) {
    if (pattern.test(message)) return hint;
  }
  return null;
}
