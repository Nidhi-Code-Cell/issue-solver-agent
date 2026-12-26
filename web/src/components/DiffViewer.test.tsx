import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { DiffViewer, MAX_ROWS_PER_FILE } from "./DiffViewer";

const ONE = `diff --git a/calc.py b/calc.py
index b4631d6..c1d98d9 100644
--- a/calc.py
+++ b/calc.py
@@ -1,4 +1,4 @@ def average(numbers):
 def average(numbers):
-    return sum(numbers) / (len(numbers) + 1)
+    return sum(numbers) / len(numbers)
 
`;

function bigDiff(rows: number): string {
  const body = Array.from({ length: rows }, (_, i) => `+line ${i}`).join("\n");
  return `diff --git a/big.txt b/big.txt\nnew file mode 100644\n--- /dev/null\n+++ b/big.txt\n@@ -0,0 +1,${rows} @@\n${body}\n`;
}

describe("DiffViewer", () => {
  it("renders nothing without a diff", () => {
    for (const diff of [null, "", "   \n "]) {
      const { container, unmount } = render(<DiffViewer diff={diff} />);
      expect(container).toBeEmptyDOMElement();
      unmount();
    }
  });

  it("shows the file, the totals and the hunk header", () => {
    render(<DiffViewer diff={ONE} />);
    expect(screen.getByText("calc.py")).toBeInTheDocument();
    expect(screen.getByText("1 file changed,")).toBeInTheDocument();
    expect(screen.getAllByText("+1").length).toBeGreaterThan(0);
    expect(screen.getAllByText("−1").length).toBeGreaterThan(0);
    expect(screen.getByText("@@ -1,4 +1,4 @@ def average(numbers):")).toBeInTheDocument();
  });

  it("marks added and removed lines, with line numbers, not by colour alone", () => {
    const { container } = render(<DiffViewer diff={ONE} />);
    const removed = container.querySelector('tr[data-kind="del"]')!;
    const added = container.querySelector('tr[data-kind="add"]')!;
    expect(removed).toHaveTextContent("return sum(numbers) / (len(numbers) + 1)");
    expect(removed).toHaveTextContent("removed:");
    expect(removed).toHaveTextContent("−");
    expect(added).toHaveTextContent("added:");
    expect(added).toHaveTextContent("+");
    expect(within(removed as HTMLElement).getAllByRole("cell")[0]).toHaveTextContent("2");
    expect(within(added as HTMLElement).getAllByRole("cell")[1]).toHaveTextContent("2");
    expect(removed).toHaveClass("bg-red-50");
    expect(added).toHaveClass("bg-green-50");
  });

  it("labels the table for screen readers", () => {
    render(<DiffViewer diff={ONE} />);
    expect(screen.getByRole("table", { name: "Changes in calc.py" })).toBeInTheDocument();
  });

  it("shows several files, each with its own counts", () => {
    const two = `${ONE}diff --git a/b.py b/b.py\n--- a/b.py\n+++ b/b.py\n@@ -1 +1,2 @@\n x\n+y\n+z\n`;
    render(<DiffViewer diff={two} />);
    expect(screen.getByText("2 files changed,")).toBeInTheDocument();
    expect(screen.getAllByRole("table")).toHaveLength(2);
    expect(screen.getByText("b.py")).toBeInTheDocument();
  });

  it("calls a new file 'New file' and a deleted one 'Deleted'", () => {
    const diff =
      "diff --git a/n.md b/n.md\nnew file mode 100644\n--- /dev/null\n+++ b/n.md\n@@ -0,0 +1 @@\n+hi\n" +
      "diff --git a/o.md b/o.md\ndeleted file mode 100644\n--- a/o.md\n+++ /dev/null\n@@ -1 +0,0 @@\n-bye\n";
    render(<DiffViewer diff={diff} />);
    expect(screen.getByText("New file")).toBeInTheDocument();
    expect(screen.getByText("Deleted")).toBeInTheDocument();
  });

  it("explains a rename with no changes and a binary file", () => {
    render(
      <DiffViewer
        diff={
          "diff --git a/a.py b/b.py\nrename from a.py\nrename to b.py\n" +
          "diff --git a/l.png b/l.png\nBinary files a/l.png and b/l.png differ\n"
        }
      />,
    );
    expect(screen.getByText("a.py → b.py")).toBeInTheDocument();
    expect(screen.getByText("Renamed without changing its contents.")).toBeInTheDocument();
    expect(screen.getByText(/Binary file: its contents are not shown/)).toBeInTheDocument();
  });

  it("shows code as text, never as HTML", () => {
    const diff = 'diff --git a/x.html b/x.html\n--- a/x.html\n+++ b/x.html\n@@ -1 +1 @@\n-<b>old</b>\n+<img src=x onerror="alert(1)">\n';
    const { container } = render(<DiffViewer diff={diff} />);
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
    expect(screen.getByText('<img src=x onerror="alert(1)">')).toBeInTheDocument();
  });

  it("falls back to the plain text when it is not a diff it can read", () => {
    const { container } = render(<DiffViewer diff={"here is a patch\nwith no headers"} />);
    expect(screen.getByText(/could not be formatted/)).toBeInTheDocument();
    expect(container.querySelector("pre")).toHaveTextContent("here is a patch");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("folds a very large file and shows the rest on request", async () => {
    const user = userEvent.setup();
    const total = MAX_ROWS_PER_FILE + 50;
    const { container } = render(<DiffViewer diff={bigDiff(total)} />);

    expect(container.querySelectorAll('tr[data-kind="add"]')).toHaveLength(MAX_ROWS_PER_FILE);
    await user.click(screen.getByRole("button", { name: "Show the other 50 lines" }));
    expect(container.querySelectorAll('tr[data-kind="add"]')).toHaveLength(total);
    expect(screen.queryByRole("button", { name: /Show the other/ })).not.toBeInTheDocument();
  });

  it("does not fold a file that fits", () => {
    const { container } = render(<DiffViewer diff={bigDiff(MAX_ROWS_PER_FILE)} />);
    expect(container.querySelectorAll('tr[data-kind="add"]')).toHaveLength(MAX_ROWS_PER_FILE);
    expect(screen.queryByRole("button", { name: /Show the other/ })).not.toBeInTheDocument();
  });

  it("keeps the totals right even when a file is folded", () => {
    render(<DiffViewer diff={bigDiff(MAX_ROWS_PER_FILE + 50)} />);
    expect(screen.getAllByText(`+${MAX_ROWS_PER_FILE + 50}`).length).toBeGreaterThan(0);
  });
});
