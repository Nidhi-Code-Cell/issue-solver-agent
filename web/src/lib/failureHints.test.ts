import { describe, expect, it } from "vitest";
import { explainFailure } from "./failureHints";

describe("explainFailure", () => {
  it.each([
    ["fetch_issue failed: GitHub request failed for o/r#9 (HTTP 404)", /could not find that issue/i],
    ["fetch_issue failed: #1 is a pull request, not an issue", /pull request/i],
    ["fetch_issue failed: GitHub request failed (HTTP 403)", /refused/i],
    ["GITHUB_TOKEN is not set (or still the placeholder)", /GITHUB_TOKEN/],
    ["diagnose_and_plan failed: The diagnosis did not identify any existing file to change", /Name the files/],
    ["generate_and_apply_patch failed: None of the candidate files can be edited (missing)", /cannot be edited/],
    ["setup_sandbox failed: dependency install failed (exit code 1): npm ERR!", /setup command failed/i],
    ["Sandbox image 'evil' is not allowed. Add it to ALLOWED_SANDBOX_IMAGES", /ALLOWED_SANDBOX_IMAGES/],
    ["Tests still failing after 3 retries (maximum 3): FAILED test_x", /make the tests pass/],
    ["Setup run timed out after 600s and was killed.", /too long/],
    ["LLM request failed (ClientError): 429 quota", /AI model/],
  ])("explains %j", (message, expected) => {
    expect(explainFailure(message)).toMatch(expected);
  });

  it("says nothing when it has nothing useful to add", () => {
    expect(explainFailure("Unexpected error: KeyError")).toBeNull();
    expect(explainFailure("")).toBeNull();
    expect(explainFailure(null)).toBeNull();
  });

  it("prefers the specific hint over a general one", () => {
    // a 404 on a pull-request number should say 'pull request', not just 'not found'
    expect(explainFailure("fetch_issue failed: #1 is a pull request, not an issue")).toMatch(/pull request/i);
  });
});
