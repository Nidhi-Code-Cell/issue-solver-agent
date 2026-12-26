import { describe, expect, it } from "vitest";
import {
  EMPTY_FORM,
  buildRequest,
  normalizeRepo,
  parseIssueLink,
  shortRepo,
  validate,
  type FormValues,
} from "./validation";

const valid: FormValues = { ...EMPTY_FORM, repoUrl: "https://github.com/octocat/hello", issueNumber: "42" };

describe("validate: repository", () => {
  it.each([
    "https://github.com/octocat/hello",
    "https://github.com/octocat/hello/",
    "https://github.com/octocat/hello.git",
    "https://github.com/my-org/my.repo_name",
    "octocat/hello",
    "  https://github.com/octocat/hello  ",
  ])("accepts %s", (repoUrl) => {
    expect(validate({ ...valid, repoUrl }).repoUrl).toBeUndefined();
  });

  it.each([
    "",
    "   ",
    "http://github.com/octocat/hello",
    "https://gitlab.com/octocat/hello",
    "https://github.com/octocat",
    "https://github.com/octocat/hello/issues/3/extra",
    "git@github.com:octocat/hello.git",
    "file:///etc/passwd",
    "not a url",
  ])("rejects %j", (repoUrl) => {
    expect(validate({ ...valid, repoUrl }).repoUrl).toBeTruthy();
  });
});

describe("validate: issue number", () => {
  it.each(["1", "42", " 7 ", "2147483647"])("accepts %j", (issueNumber) => {
    expect(validate({ ...valid, issueNumber }).issueNumber).toBeUndefined();
  });

  it.each(["", "0", "-3", "1.5", "abc", "12abc", "2147483648", "1e3", "+5"])("rejects %j", (issueNumber) => {
    expect(validate({ ...valid, issueNumber }).issueNumber).toBeTruthy();
  });
});

describe("validate: advanced fields", () => {
  it.each(["1", "3", "10"])("accepts %s retries", (maxRetries) => {
    expect(validate({ ...valid, maxRetries }).maxRetries).toBeUndefined();
  });

  it.each(["0", "11", "-1", "2.5", "x"])("rejects %s retries", (maxRetries) => {
    expect(validate({ ...valid, maxRetries }).maxRetries).toBeTruthy();
  });

  it("allows retries to be left blank (the server default applies)", () => {
    expect(validate({ ...valid, maxRetries: "" }).maxRetries).toBeUndefined();
  });

  it("accepts ordinary image names and rejects odd ones", () => {
    expect(validate({ ...valid, sandboxImage: "node:20-slim" }).sandboxImage).toBeUndefined();
    expect(validate({ ...valid, sandboxImage: "ghcr.io/org/img:1.2" }).sandboxImage).toBeUndefined();
    for (const bad of ["Node:20", "has space", "--privileged", "a;b"]) {
      expect(validate({ ...valid, sandboxImage: bad }).sandboxImage).toBeTruthy();
    }
  });

  it("limits command length to what the server stores", () => {
    expect(validate({ ...valid, testCommand: "x".repeat(256) }).testCommand).toBeUndefined();
    expect(validate({ ...valid, testCommand: "x".repeat(257) }).testCommand).toBeTruthy();
    expect(validate({ ...valid, setupCommand: "x".repeat(257) }).setupCommand).toBeTruthy();
  });

  it("reports every problem at once, not only the first", () => {
    const errors = validate({ ...valid, repoUrl: "", issueNumber: "x", maxRetries: "99" });
    expect(Object.keys(errors).sort()).toEqual(["issueNumber", "maxRetries", "repoUrl"]);
  });

  it("has no errors for the default form with a repository and issue", () => {
    expect(validate(valid)).toEqual({});
  });
});

describe("buildRequest", () => {
  it("sends only the two required fields when everything else is default or blank", () => {
    expect(buildRequest(valid)).toEqual({ repo_url: "https://github.com/octocat/hello", issue_number: 42 });
  });

  it("includes values the user changed", () => {
    expect(
      buildRequest({
        ...valid,
        testCommand: "npm test",
        maxRetries: "5",
        sandboxImage: " node:20-slim ",
        setupCommand: " npm install ",
      }),
    ).toEqual({
      repo_url: "https://github.com/octocat/hello",
      issue_number: 42,
      test_command: "npm test",
      max_retries: 5,
      sandbox_image: "node:20-slim",
      setup_command: "npm install",
    });
  });

  it("expands owner/repo and sends the issue number as a number", () => {
    const request = buildRequest({ ...valid, repoUrl: "octocat/hello", issueNumber: " 007 " });
    expect(request.repo_url).toBe("https://github.com/octocat/hello");
    expect(request.issue_number).toBe(7);
  });

  it("omits a blank test command so the server default applies", () => {
    expect(buildRequest({ ...valid, testCommand: "   " }).test_command).toBeUndefined();
  });
});

describe("parseIssueLink / normalizeRepo / shortRepo", () => {
  it("splits an issue link into repository and number", () => {
    expect(parseIssueLink("https://github.com/octocat/hello/issues/42")).toEqual({
      repoUrl: "https://github.com/octocat/hello",
      issueNumber: "42",
    });
    expect(parseIssueLink(" https://github.com/octocat/hello/issues/7/ ")?.issueNumber).toBe("7");
    expect(parseIssueLink("https://github.com/octocat/hello/issues/7#issuecomment-1")?.issueNumber).toBe("7");
  });

  it("ignores anything that is not an issue link", () => {
    expect(parseIssueLink("https://github.com/octocat/hello")).toBeNull();
    expect(parseIssueLink("https://github.com/octocat/hello/pull/3")).toBeNull();
    expect(parseIssueLink("https://example.com/octocat/hello/issues/3")).toBeNull();
    expect(parseIssueLink("")).toBeNull();
  });

  it("normalizes shorthand and leaves everything else alone", () => {
    expect(normalizeRepo("octocat/hello")).toBe("https://github.com/octocat/hello");
    expect(normalizeRepo(" https://github.com/a/b ")).toBe("https://github.com/a/b");
    expect(normalizeRepo("nonsense")).toBe("nonsense");
  });

  it("shortens a repository URL for lists", () => {
    expect(shortRepo("https://github.com/octocat/hello")).toBe("octocat/hello");
    expect(shortRepo("https://github.com/octocat/hello.git")).toBe("octocat/hello");
  });
});
