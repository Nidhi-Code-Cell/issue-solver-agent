import { describe, expect, it } from "vitest";
import { countRows, diffStats, isDisplayable, limitRows, parseDiff } from "./diff";

const MODIFIED = `diff --git a/calc.py b/calc.py
index b4631d6..c1d98d9 100644
--- a/calc.py
+++ b/calc.py
@@ -1,6 +1,6 @@ def average(numbers):
 def average(numbers):
     """Return the arithmetic mean of a non-empty list of numbers."""
-    return sum(numbers) / (len(numbers) + 1)
+    return sum(numbers) / len(numbers)
 
 
 def clamp(value, low, high):
`;

describe("parseDiff: a modified file", () => {
  const [file] = parseDiff(MODIFIED);

  it("finds the file, its status and its counts", () => {
    expect(parseDiff(MODIFIED)).toHaveLength(1);
    expect(file).toMatchObject({
      path: "calc.py",
      oldPath: "calc.py",
      newPath: "calc.py",
      status: "modified",
      binary: false,
      additions: 1,
      deletions: 1,
    });
  });

  it("keeps the hunk header with its function name", () => {
    expect(file?.hunks).toHaveLength(1);
    expect(file?.hunks[0]?.header).toBe("@@ -1,6 +1,6 @@ def average(numbers):");
  });

  it("numbers the lines on both sides", () => {
    const rows = file?.hunks[0]?.lines.map((l) => [l.kind, l.oldNo, l.newNo, l.text]);
    expect(rows).toEqual([
      ["context", 1, 1, "def average(numbers):"],
      ["context", 2, 2, '    """Return the arithmetic mean of a non-empty list of numbers."""'],
      ["del", 3, null, "    return sum(numbers) / (len(numbers) + 1)"],
      ["add", null, 3, "    return sum(numbers) / len(numbers)"],
      ["context", 4, 4, ""],
      ["context", 5, 5, ""],
      ["context", 6, 6, "def clamp(value, low, high):"],
    ]);
  });
});

describe("parseDiff: other kinds of change", () => {
  it("reads a new file", () => {
    const [file] = parseDiff(`diff --git a/README.md b/README.md
new file mode 100644
index 0000000..a36989c
--- /dev/null
+++ b/README.md
@@ -0,0 +1,3 @@
+# Example Project
+
+This is a small example project.
`);
    expect(file).toMatchObject({ path: "README.md", status: "added", oldPath: null, additions: 3, deletions: 0 });
    expect(file?.hunks[0]?.lines.map((l) => l.newNo)).toEqual([1, 2, 3]);
    expect(file?.hunks[0]?.lines.every((l) => l.oldNo === null)).toBe(true);
  });

  it("reads a deleted file", () => {
    const [file] = parseDiff(`diff --git a/old.py b/old.py
deleted file mode 100644
index 3b1e15c..0000000
--- a/old.py
+++ /dev/null
@@ -1,2 +0,0 @@
-x = 1
-y = 2
`);
    expect(file).toMatchObject({ path: "old.py", status: "deleted", newPath: null, additions: 0, deletions: 2 });
  });

  it("reads a rename with no content change", () => {
    const [file] = parseDiff(`diff --git a/a.py b/b.py
similarity index 100%
rename from a.py
rename to b.py
`);
    expect(file).toMatchObject({ status: "renamed", path: "a.py → b.py", hunks: [] });
  });

  it("reads a rename that also changes content", () => {
    const [file] = parseDiff(`diff --git a/a.py b/b.py
similarity index 80%
rename from a.py
rename to b.py
--- a/a.py
+++ b/b.py
@@ -1 +1 @@
-old
+new
`);
    expect(file).toMatchObject({ status: "renamed", path: "a.py → b.py", additions: 1, deletions: 1 });
  });

  it("recognises an empty new file and an emptied-out deleted file, which have no ---/+++ lines", () => {
    const files = parseDiff(
      "diff --git a/e.txt b/e.txt\nnew file mode 100644\nindex 0000000..e69de29\n" +
        "diff --git a/g.txt b/g.txt\ndeleted file mode 100644\nindex e69de29..0000000\n",
    );
    expect(files.map((f) => [f.path, f.status])).toEqual([
      ["e.txt", "added"],
      ["g.txt", "deleted"],
    ]);
    expect(files.every((f) => f.hunks.length === 0)).toBe(true);
  });
  it("recognises a binary file", () => {
    const [file] = parseDiff(`diff --git a/logo.png b/logo.png
index 1111111..2222222 100644
Binary files a/logo.png and b/logo.png differ
`);
    expect(file).toMatchObject({ path: "logo.png", binary: true, hunks: [] });
  });

  it("reads the 'no newline at end of file' marker as a note, not a change", () => {
    const [file] = parseDiff(`diff --git a/x.txt b/x.txt
--- a/x.txt
+++ b/x.txt
@@ -1 +1 @@
-old
\\ No newline at end of file
+new
\\ No newline at end of file
`);
    const lines = file?.hunks[0]?.lines ?? [];
    expect(lines.map((l) => l.kind)).toEqual(["del", "note", "add", "note"]);
    expect(lines[1]?.text).toBe("No newline at end of file");
    expect(file).toMatchObject({ additions: 1, deletions: 1 });
  });
});

describe("parseDiff: several files and hunks", () => {
  const TWO = `diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1,3 +1,3 @@
 one
-two
+TWO
 three
@@ -10,2 +10,3 @@
 ten
+eleven
 twelve
diff --git a/b.py b/b.py
--- a/b.py
+++ b/b.py
@@ -1 +1 @@
-b
+B
`;

  it("separates the files", () => {
    const files = parseDiff(TWO);
    expect(files.map((f) => f.path)).toEqual(["a.py", "b.py"]);
    expect(files.map((f) => [f.additions, f.deletions])).toEqual([
      [2, 1],
      [1, 1],
    ]);
  });

  it("keeps the hunks of one file apart and numbers each from its own header", () => {
    const [a] = parseDiff(TWO);
    expect(a?.hunks).toHaveLength(2);
    expect(a?.hunks[1]?.lines.map((l) => [l.kind, l.oldNo, l.newNo])).toEqual([
      ["context", 10, 10],
      ["add", null, 11],
      ["context", 11, 12],
    ]);
  });

  it("gives every file its own key", () => {
    const keys = parseDiff(TWO).map((f) => f.key);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it("totals the changes", () => {
    expect(diffStats(parseDiff(TWO))).toEqual({ files: 2, additions: 3, deletions: 2 });
  });
});

describe("parseDiff: tricky content", () => {
  it("does not mistake a removed line that starts with '-- ' for a file header", () => {
    // The removed line's text is "-- comment", so the diff line reads "--- comment".
    const [file] = parseDiff(`diff --git a/q.sql b/q.sql
--- a/q.sql
+++ b/q.sql
@@ -1,3 +1,3 @@
 select 1;
--- comment
+-- new comment
 select 2;
`);
    expect(file?.hunks[0]?.lines.map((l) => [l.kind, l.text])).toEqual([
      ["context", "select 1;"],
      ["del", "-- comment"],
      ["add", "-- new comment"],
      ["context", "select 2;"],
    ]);
    expect(file).toMatchObject({ additions: 1, deletions: 1, path: "q.sql" });
  });

  it("does not mistake an added line that starts with '++ ' for a file header", () => {
    const [file] = parseDiff(`diff --git a/p.txt b/p.txt
--- a/p.txt
+++ b/p.txt
@@ -1 +1,2 @@
 keep
+++ not a header
`);
    expect(file?.hunks[0]?.lines.map((l) => [l.kind, l.text])).toEqual([
      ["context", "keep"],
      ["add", "++ not a header"],
    ]);
  });

  it("does not treat file content that looks like a diff header as a new file", () => {
    const [file, extra] = parseDiff(`diff --git a/doc.md b/doc.md
--- a/doc.md
+++ b/doc.md
@@ -1,2 +1,3 @@
 intro
+diff --git a/fake b/fake
 outro
`);
    expect(extra).toBeUndefined();
    expect(file?.additions).toBe(1);
  });

  it("copes with a blank context line whose space was stripped", () => {
    const [file] = parseDiff("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1,3 +1,3 @@\n a\n\n-b\n+B\n");
    expect(file?.hunks[0]?.lines.map((l) => l.kind)).toEqual(["context", "context", "del", "add"]);
  });

  it("copes with Windows line endings", () => {
    const [file] = parseDiff(MODIFIED.replace(/\n/g, "\r\n"));
    expect(file?.additions).toBe(1);
    expect(file?.hunks[0]?.lines[2]?.text).toBe("    return sum(numbers) / (len(numbers) + 1)");
  });

  it("keeps odd text exactly as written (it is shown as text, never as HTML)", () => {
    const [file] = parseDiff(
      'diff --git a/x.html b/x.html\n--- a/x.html\n+++ b/x.html\n@@ -1 +1 @@\n-<b>old</b>\n+<script>alert("x")</script>\n',
    );
    expect(file?.hunks[0]?.lines[1]?.text).toBe('<script>alert("x")</script>');
  });

  it("reads a hunk header with a single-line range (no comma)", () => {
    const [file] = parseDiff("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -3 +3 @@\n-a\n+b\n");
    expect(file?.hunks[0]?.lines.map((l) => [l.oldNo, l.newNo])).toEqual([
      [3, null],
      [null, 3],
    ]);
  });

  it("reads file names with spaces and quotes", () => {
    const [file] = parseDiff('diff --git "a/my file.py" "b/my file.py"\n--- "a/my file.py"\n+++ "b/my file.py"\n@@ -1 +1 @@\n-a\n+b\n');
    expect(file?.path).toBe("my file.py");
  });

  it("reads a plain unified diff that has no 'diff --git' line", () => {
    const files = parseDiff("--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n--- a/y.py\n+++ b/y.py\n@@ -1 +1 @@\n-c\n+d\n");
    expect(files.map((f) => f.path)).toEqual(["x.py", "y.py"]);
  });
});

describe("parseDiff: input it cannot read", () => {
  it.each([["", "empty"], ["just some words\nand more", "plain text"], ["\n\n", "blank lines"]])(
    "returns nothing for %j (%s)",
    (text) => {
      expect(parseDiff(text)).toEqual([]);
    },
  );

  it("survives a truncated hunk (fewer lines than the header promises)", () => {
    const [file] = parseDiff("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1,5 +1,5 @@\n a\n-b\n");
    expect(file?.hunks[0]?.lines.map((l) => l.kind)).toEqual(["context", "del"]);
  });

  it("survives a hunk header that lies about its length (more lines than promised)", () => {
    const [file] = parseDiff("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n+extra\n");
    expect(file?.hunks[0]?.lines.map((l) => l.kind)).toEqual(["del", "add"]);
  });

  it("does not hang or throw on a very large number", () => {
    const [file] = parseDiff("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -99999999999 +99999999999 @@\n-a\n+b\n");
    expect(file?.hunks[0]?.lines).toHaveLength(2);
  });
});

describe("isDisplayable", () => {
  it("is true when there is something to draw", () => {
    expect(isDisplayable(parseDiff(MODIFIED))).toBe(true);
    expect(isDisplayable(parseDiff("diff --git a/a b/b\nrename from a\nrename to b\n"))).toBe(true);
    expect(isDisplayable(parseDiff("diff --git a/l.png b/l.png\nBinary files a/l.png and b/l.png differ\n"))).toBe(true);
  });

  it("is false when the text was not a diff", () => {
    expect(isDisplayable([])).toBe(false);
    expect(isDisplayable(parseDiff("diff --git a/x b/x\nindex 1..2 100644\n"))).toBe(false);
  });
});

describe("countRows / limitRows", () => {
  const hunk = (n: number, header = "@@ -1 +1 @@") => ({
    header,
    lines: Array.from({ length: n }, (_, i) => ({ kind: "context" as const, text: `l${i}`, oldNo: i + 1, newNo: i + 1 })),
  });

  it("counts the rows over all hunks", () => {
    expect(countRows([hunk(3), hunk(4)])).toBe(7);
    expect(countRows([])).toBe(0);
  });

  it("returns everything when it fits", () => {
    const hunks = [hunk(3), hunk(4)];
    expect(countRows(limitRows(hunks, 7))).toBe(7);
    expect(countRows(limitRows(hunks, 100))).toBe(7);
  });

  it("cuts in the middle of a hunk at the limit", () => {
    const cut = limitRows([hunk(3, "A"), hunk(4, "B")], 5);
    expect(cut.map((h) => [h.header, h.lines.length])).toEqual([["A", 3], ["B", 2]]);
  });

  it("drops hunks that start after the limit", () => {
    const cut = limitRows([hunk(3, "A"), hunk(4, "B")], 3);
    expect(cut.map((h) => h.header)).toEqual(["A"]);
  });

  it("returns nothing for a limit of zero, and does not change its input", () => {
    const original = [hunk(3)];
    expect(limitRows(original, 0)).toEqual([]);
    limitRows(original, 1);
    expect(original[0]?.lines).toHaveLength(3);
  });
});
