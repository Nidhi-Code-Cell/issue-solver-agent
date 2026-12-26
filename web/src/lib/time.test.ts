import { describe, expect, it } from "vitest";
import { timeAgo } from "./time";

const NOW = new Date("2026-12-26T12:00:00Z");

describe("timeAgo", () => {
  it.each([
    ["2026-12-26T11:59:30Z", "just now"],
    ["2026-12-26T12:00:30Z", "just now"], // slightly in the future: clock skew, not "in the future"
    ["2026-12-26T11:55:00Z", "5 min ago"],
    ["2026-12-26T09:00:00Z", "3 h ago"],
    ["2026-12-24T12:00:00Z", "2 d ago"],
    ["2026-10-01T08:00:00Z", "2026-10-01"],
  ])("%s -> %s", (iso, expected) => {
    expect(timeAgo(iso, NOW)).toBe(expected);
  });

  it("returns nothing for a value that is not a date", () => {
    expect(timeAgo("garbage", NOW)).toBe("");
  });
});
