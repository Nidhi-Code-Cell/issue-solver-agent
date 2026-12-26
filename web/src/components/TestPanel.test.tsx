import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TestPanel } from "./TestPanel";

const LOG = "collected 3 items\n\ntest_calc.py ...\n\n============ 3 passed in 0.05s ============\n";

describe("TestPanel", () => {
  it("shows nothing when there is no result at all", () => {
    const { container } = render(<TestPanel passed={null} output={null} sandboxImage={null} setupCommand={null} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows a passing run with its one-line summary", () => {
    render(<TestPanel passed output={LOG} sandboxImage={null} setupCommand={null} />);
    expect(screen.getByText("Tests passed")).toHaveClass("bg-green-100");
    expect(screen.getByText("3 passed in 0.05s")).toBeInTheDocument();
  });

  it("shows a failing run in red", () => {
    render(<TestPanel passed={false} output="1 failed in 0.1s" sandboxImage={null} setupCommand={null} />);
    expect(screen.getByText("Tests failed")).toHaveClass("bg-red-100");
  });

  it("says when there is a log but no verdict", () => {
    render(<TestPanel passed={null} output="partial output" sandboxImage={null} setupCommand={null} />);
    expect(screen.getByText("No test result")).toBeInTheDocument();
  });

  it("keeps the full log folded until asked for", () => {
    render(<TestPanel passed output={LOG} sandboxImage={null} setupCommand={null} />);
    const log = screen.getByLabelText("Test log");
    expect(log.closest("details")).not.toHaveAttribute("open");
    expect(log).toHaveTextContent("collected 3 items");
    expect(screen.getByText("Show the full test log")).toBeInTheDocument();
  });

  it("makes the log reachable by keyboard so a long one can be scrolled", () => {
    render(<TestPanel passed output={LOG} sandboxImage={null} setupCommand={null} />);
    expect(screen.getByLabelText("Test log")).toHaveAttribute("tabindex", "0");
  });

  it("tells where the tests ran when a custom image or setup was used", () => {
    render(<TestPanel passed output={LOG} sandboxImage="node:20-slim" setupCommand="npm install" />);
    expect(screen.getByText("Ran in image node:20-slim, after running npm install.")).toBeInTheDocument();
  });

  it("does not mention where it ran for a default run", () => {
    render(<TestPanel passed output={LOG} sandboxImage={null} setupCommand={null} />);
    expect(screen.queryByText(/Ran in/)).not.toBeInTheDocument();
  });

  it("shows log text as text, never as HTML", () => {
    const { container } = render(
      <TestPanel passed={false} output={'<script>alert(1)</script> FAILED'} sandboxImage={null} setupCommand={null} />,
    );
    expect(container.querySelector("script")).toBeNull();
    expect(screen.getByLabelText("Test log")).toHaveTextContent("<script>alert(1)</script>");
  });
});
