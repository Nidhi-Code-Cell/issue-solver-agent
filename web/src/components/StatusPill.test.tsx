import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { StatusPill } from "./StatusPill";

describe("StatusPill", () => {
  it("shows a spinner only while the agent is working", () => {
    const { container, rerender } = render(<StatusPill status="running" />);
    expect(container.querySelector(".animate-spin")).not.toBeNull();
    rerender(<StatusPill status="queued" />);
    expect(container.querySelector(".animate-spin")).not.toBeNull();
    for (const status of ["awaiting_approval", "completed", "failed", "rejected", "cancelled"]) {
      rerender(<StatusPill status={status} />);
      expect(container.querySelector(".animate-spin")).toBeNull();
    }
  });

  it("uses the colour of the status", () => {
    const { rerender } = render(<StatusPill status="awaiting_approval" />);
    expect(screen.getByText("Needs approval")).toHaveClass("bg-amber-100");
    rerender(<StatusPill status="completed" />);
    expect(screen.getByText("PR opened")).toHaveClass("bg-green-100");
    rerender(<StatusPill status="failed" />);
    expect(screen.getByText("Failed")).toHaveClass("bg-red-100");
    rerender(<StatusPill status="running" />);
    expect(screen.getByText("Running")).toHaveClass("bg-blue-100");
  });

  it("exposes the raw status for scripts and tests", () => {
    render(<StatusPill status="awaiting_approval" />);
    expect(screen.getByText("Needs approval")).toHaveAttribute("data-status", "awaiting_approval");
  });
});
