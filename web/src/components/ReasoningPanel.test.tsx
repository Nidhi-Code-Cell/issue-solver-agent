import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ReasoningPanel } from "./ReasoningPanel";

describe("ReasoningPanel", () => {
  it("shows the root cause and the plan as formatted text", () => {
    render(
      <ReasoningPanel
        rootCause={"The slice bound drops the **last** item."}
        plan={"1. Remove the `- 1`\n2. Run the tests"}
        working={false}
      />,
    );
    expect(screen.getByRole("region", { name: "Root cause" })).toBeInTheDocument();
    expect(screen.getByText("last").tagName).toBe("STRONG");
    expect(screen.getByRole("region", { name: "Implementation plan" })).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
  });

  it("shows nothing for a finished run that never got that far", () => {
    const { container } = render(<ReasoningPanel rootCause={null} plan={null} working={false} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("says the agent has not got there yet while it is still working", () => {
    render(<ReasoningPanel rootCause={null} plan={null} working />);
    expect(screen.getAllByText(/has not worked this out yet/)).toHaveLength(2);
  });

  it("shows what exists and waits for the rest", () => {
    render(<ReasoningPanel rootCause="Because of an off-by-one." plan={null} working />);
    expect(screen.getByText("Because of an off-by-one.")).toBeInTheDocument();
    expect(screen.getAllByText(/has not worked this out yet/)).toHaveLength(1);
  });

  it("does not promise a plan on a run that is not working any more", () => {
    render(<ReasoningPanel rootCause="Because." plan={null} working={false} />);
    expect(screen.queryByRole("region", { name: "Implementation plan" })).not.toBeInTheDocument();
  });
});
