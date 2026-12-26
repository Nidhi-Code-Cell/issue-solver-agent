import { afterEach, describe, expect, it, vi } from "vitest";
import { MAX_COMMENT_CHARS, MAX_REVIEWER_CHARS, loadReviewer, saveReviewer, validateDecision } from "./reviewer";
import { testSummary } from "./testSummary";

afterEach(() => {
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("validateDecision", () => {
  it("accepts a name with or without a comment", () => {
    expect(validateDecision("alice", "")).toEqual({});
    expect(validateDecision("  alice  ", "Looks good")).toEqual({});
  });

  it.each(["", "   ", "\t"])("requires a name (%j)", (name) => {
    expect(validateDecision(name, "").reviewer).toBeTruthy();
  });

  it("limits the name to what the server stores", () => {
    expect(validateDecision("a".repeat(MAX_REVIEWER_CHARS), "").reviewer).toBeUndefined();
    expect(validateDecision("a".repeat(MAX_REVIEWER_CHARS + 1), "").reviewer).toBeTruthy();
  });

  it("limits the comment to what the server accepts", () => {
    expect(validateDecision("a", "x".repeat(MAX_COMMENT_CHARS)).comment).toBeUndefined();
    expect(validateDecision("a", "x".repeat(MAX_COMMENT_CHARS + 1)).comment).toBeTruthy();
  });

  it("measures the limits on trimmed text, as the server does", () => {
    expect(validateDecision(`  ${"a".repeat(MAX_REVIEWER_CHARS)}  `, "").reviewer).toBeUndefined();
    expect(validateDecision("a", `  ${"x".repeat(MAX_COMMENT_CHARS)}  `).comment).toBeUndefined();
  });

  it("reports both problems at once", () => {
    const errors = validateDecision("", "x".repeat(MAX_COMMENT_CHARS + 1));
    expect(Object.keys(errors).sort()).toEqual(["comment", "reviewer"]);
  });
});

describe("remembering the reviewer's name", () => {
  it("returns nothing before a name was saved", () => {
    expect(loadReviewer()).toBe("");
  });

  it("returns the saved name", () => {
    saveReviewer("alice");
    expect(loadReviewer()).toBe("alice");
  });

  it("keeps working when the browser blocks storage", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    expect(loadReviewer()).toBe("");
    expect(() => saveReviewer("alice")).not.toThrow();
  });
});

describe("testSummary", () => {
  it("takes the last line without pytest's padding", () => {
    expect(testSummary("collected 3 items\n\ntest_x.py ...\n\n============ 3 passed in 0.05s ============\n")).toBe(
      "3 passed in 0.05s",
    );
  });

  it("takes the last line of a log without padding (node's runner)", () => {
    expect(testSummary("# tests 2\n# pass 2\n# duration_ms 539.8\n")).toBe("# duration_ms 539.8");
  });

  it("ignores trailing blank lines and rules", () => {
    expect(testSummary("ok\n\n\n-----\n")).toBe("ok");
  });

  it("is empty when there is no log", () => {
    expect(testSummary(null)).toBe("");
    expect(testSummary("")).toBe("");
    expect(testSummary("\n\n  \n")).toBe("");
  });
});
