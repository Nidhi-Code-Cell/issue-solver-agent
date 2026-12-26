import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Markdown } from "./Markdown";

describe("Markdown", () => {
  it("renders the usual formatting", () => {
    render(<Markdown text={"**bold** and `code`\n\n1. first\n2. second\n\n- one\n- two"} />);
    expect(screen.getByText("bold").tagName).toBe("STRONG");
    expect(screen.getByText("code").tagName).toBe("CODE");
    expect(screen.getAllByRole("list")).toHaveLength(2);
    expect(screen.getAllByRole("listitem")).toHaveLength(4);
    expect(screen.getByText("first")).toBeInTheDocument();
  });

  it("renders a fenced code block", () => {
    const { container } = render(<Markdown text={"```python\nprint('hi')\n```"} />);
    expect(container.querySelector("pre code")?.textContent).toContain("print('hi')");
  });

  it("shows headings at a size that fits a card", () => {
    render(<Markdown text={"# Big\n\n## Medium\n\n### Small"} />);
    expect(screen.getAllByRole("heading").map((h) => h.tagName)).toEqual(["H3", "H3", "H4"]);
  });

  it("never turns raw HTML in the text into elements", () => {
    const { container } = render(
      <Markdown text={'<script>window.__hacked = true</script><img src="x" onerror="window.__hacked = true">hi <b>there</b>'} />,
    );
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
    expect((window as unknown as { __hacked?: boolean }).__hacked).toBeUndefined();
  });

  it("drops a javascript: link but keeps its words", () => {
    render(<Markdown text="[click me](javascript:alert(1))" />);
    expect(screen.getByText("click me")).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("opens ordinary links in a new tab without giving the opener away", () => {
    render(<Markdown text="[docs](https://example.com/docs)" />);
    const link = screen.getByRole("link", { name: "docs" });
    expect(link).toHaveAttribute("href", "https://example.com/docs");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(link.getAttribute("rel")).toContain("noreferrer");
  });

  it("does not load images (a remote image would reveal who is reading)", () => {
    const { container } = render(<Markdown text="![a tracking pixel](https://evil.example/p.png)" />);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText("a tracking pixel")).toBeInTheDocument();
  });

  it("copes with empty and odd input", () => {
    const { container } = render(<Markdown text="" />);
    expect(container.textContent).toBe("");
    render(<Markdown text={"\u0000 ]( [ [] <<<>>> **unclosed"} />);
    expect(screen.getByText(/unclosed/)).toBeInTheDocument();
  });
});
