import { describe, expect, it } from "vitest";
import { isFinal, isWorking, statusView } from "./status";

describe("statusView", () => {
  it.each([
    ["queued", "Queued", "slate", true],
    ["running", "Running", "blue", true],
    ["awaiting_approval", "Needs approval", "amber", false],
    ["completed", "PR opened", "green", false],
    ["rejected", "Rejected", "slate", false],
    ["failed", "Failed", "red", false],
    ["cancelled", "Cancelled", "slate", false],
  ])("shows %s as %s", (status, label, tone, busy) => {
    expect(statusView(status)).toEqual({ label, tone, busy });
  });

  it("shows a status it does not know in plain words instead of breaking", () => {
    expect(statusView("waiting_for_quota")).toEqual({
      label: "waiting for quota",
      tone: "slate",
      busy: false,
    });
  });
});

describe("isWorking / isFinal", () => {
  it("is working only while the agent itself is busy", () => {
    expect(["queued", "running"].every(isWorking)).toBe(true);
    expect(["awaiting_approval", "completed", "failed", "rejected", "cancelled"].some(isWorking)).toBe(false);
  });

  it("is final once nothing changes by itself", () => {
    expect(["completed", "rejected", "failed", "cancelled"].every(isFinal)).toBe(true);
    expect(["queued", "running", "awaiting_approval"].some(isFinal)).toBe(false);
  });

  it("treats an unknown status as not final, so the page keeps checking", () => {
    expect(isFinal("something_new")).toBe(false);
  });
});
