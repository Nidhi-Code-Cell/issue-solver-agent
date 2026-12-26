/** Parses a git unified diff into files, hunks and numbered lines, for display. */

export type LineKind = "add" | "del" | "context" | "note";
export type FileStatus = "modified" | "added" | "deleted" | "renamed";

export interface DiffLine {
  kind: LineKind;
  /** The line without its leading + / - / space. */
  text: string;
  oldNo: number | null;
  newNo: number | null;
}

export interface DiffHunk {
  /** The ``@@ -1,6 +1,6 @@ function_name`` line. */
  header: string;
  lines: DiffLine[];
}

export interface DiffFile {
  key: string;
  oldPath: string | null;
  newPath: string | null;
  /** The name to show: the new path, or ``old → new`` for a rename. */
  path: string;
  status: FileStatus;
  binary: boolean;
  hunks: DiffHunk[];
  additions: number;
  deletions: number;
}

const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$/;
const GIT_HEADER = /^diff --git "?a\/(.+?)"? "?b\/(.+?)"?$/;

function cleanPath(raw: string): string | null {
  let path = raw.split("\t")[0] ?? "";
  path = path.trim();
  if (path === "/dev/null") return null;
  if (path.startsWith('"') && path.endsWith('"') && path.length >= 2) path = path.slice(1, -1);
  return path.replace(/^[ab]\//, "");
}

interface Draft {
  oldPath: string | null;
  newPath: string | null;
  status: FileStatus;
  binary: boolean;
  hunks: DiffHunk[];
}

function finish(draft: Draft, index: number): DiffFile {
  let additions = 0;
  let deletions = 0;
  for (const hunk of draft.hunks) {
    for (const line of hunk.lines) {
      if (line.kind === "add") additions += 1;
      else if (line.kind === "del") deletions += 1;
    }
  }
  const path =
    draft.status === "renamed" && draft.oldPath && draft.newPath
      ? `${draft.oldPath} → ${draft.newPath}`
      : (draft.newPath ?? draft.oldPath ?? "(unknown file)");
  return {
    key: `${index}-${draft.newPath ?? draft.oldPath ?? ""}`,
    oldPath: draft.oldPath,
    newPath: draft.newPath,
    path,
    status: draft.status,
    binary: draft.binary,
    hunks: draft.hunks,
    additions,
    deletions,
  };
}

function newDraft(oldPath: string | null = null, newPath: string | null = null): Draft {
  return { oldPath, newPath, status: "modified", binary: false, hunks: [] };
}

/**
 * Parse ``text`` (the output of ``git diff``). Anything it cannot make sense of is skipped, so the
 * result may be empty; callers should then show the raw text instead.
 *
 * Inside a hunk the line counts from the ``@@`` header decide where it ends. Prefixes alone are not
 * enough: a removed line whose text begins with ``-- `` reads exactly like a ``--- file`` header.
 */
export function parseDiff(text: string): DiffFile[] {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  if (lines.at(-1) === "") lines.pop();

  const drafts: Draft[] = [];
  let current: Draft | null = null;
  let i = 0;

  while (i < lines.length) {
    const line = lines[i] ?? "";

    if (line.startsWith("diff --git ")) {
      const match = GIT_HEADER.exec(line);
      current = newDraft(match?.[1] ?? null, match?.[2] ?? null);
      drafts.push(current);
      i += 1;
      continue;
    }

    const hunk = HUNK.exec(line);
    if (hunk) {
      if (!current) {
        current = newDraft();
        drafts.push(current);
      }
      let oldNo = Number(hunk[1]);
      let newNo = Number(hunk[3]);
      let oldLeft = hunk[2] === undefined ? 1 : Number(hunk[2]);
      let newLeft = hunk[4] === undefined ? 1 : Number(hunk[4]);
      const body: DiffLine[] = [];
      i += 1;

      while (i < lines.length) {
        const row = lines[i] ?? "";
        const sign = row.charAt(0);
        if (sign === "\\") {
          body.push({ kind: "note", text: row.replace(/^\\ ?/, ""), oldNo: null, newNo: null });
        } else if (oldLeft <= 0 && newLeft <= 0) {
          break;
        } else if (sign === "+") {
          body.push({ kind: "add", text: row.slice(1), oldNo: null, newNo });
          newNo += 1;
          newLeft -= 1;
        } else if (sign === "-") {
          body.push({ kind: "del", text: row.slice(1), oldNo, newNo: null });
          oldNo += 1;
          oldLeft -= 1;
        } else if (sign === " " || row === "") {
          // Some tools strip the trailing space of a blank context line.
          body.push({ kind: "context", text: row.slice(1), oldNo, newNo });
          oldNo += 1;
          newNo += 1;
          oldLeft -= 1;
          newLeft -= 1;
        } else {
          break; // not part of this hunk: the diff is malformed here
        }
        i += 1;
      }
      current.hunks.push({ header: line, lines: body });
      continue;
    }

    // File-level header lines, before the first hunk of a file.
    if (line.startsWith("--- ")) {
      const next = lines[i + 1] ?? "";
      if (next.startsWith("+++ ")) {
        if (!current || current.hunks.length > 0) {
          current = newDraft();
          drafts.push(current);
        }
        current.oldPath = cleanPath(line.slice(4));
        current.newPath = cleanPath(next.slice(4));
        if (current.oldPath === null && current.newPath !== null) current.status = "added";
        if (current.newPath === null && current.oldPath !== null) current.status = "deleted";
        i += 2;
        continue;
      }
    }

    if (current) {
      if (line.startsWith("new file mode")) current.status = "added";
      else if (line.startsWith("deleted file mode")) current.status = "deleted";
      else if (line.startsWith("rename from ")) {
        current.status = "renamed";
        current.oldPath = line.slice("rename from ".length);
      } else if (line.startsWith("rename to ")) {
        current.status = "renamed";
        current.newPath = line.slice("rename to ".length);
      } else if (line.startsWith("Binary files ") || line.startsWith("GIT binary patch")) {
        current.binary = true;
      }
    }
    i += 1;
  }

  return drafts.map(finish);
}

/** Total added and removed lines over all files. */
export function diffStats(files: DiffFile[]): { files: number; additions: number; deletions: number } {
  return {
    files: files.length,
    additions: files.reduce((sum, f) => sum + f.additions, 0),
    deletions: files.reduce((sum, f) => sum + f.deletions, 0),
  };
}

/** True if the parse found something worth drawing (a hunk, a binary file, or a rename). */
export function isDisplayable(files: DiffFile[]): boolean {
  return files.some((f) => f.hunks.length > 0 || f.binary || f.status === "renamed" || f.status === "added");
}

/** Total number of drawn rows in a list of hunks. */
export function countRows(hunks: DiffHunk[]): number {
  return hunks.reduce((sum, hunk) => sum + hunk.lines.length, 0);
}

/**
 * The first ``max`` rows of ``hunks``, cut at a row boundary (a hunk may be cut in the middle).
 * Hunks that start after the limit are dropped, so a huge change does not freeze the page.
 */
export function limitRows(hunks: DiffHunk[], max: number): DiffHunk[] {
  const kept: DiffHunk[] = [];
  let left = max;
  for (const hunk of hunks) {
    if (left <= 0) break;
    kept.push(hunk.lines.length <= left ? hunk : { ...hunk, lines: hunk.lines.slice(0, left) });
    left -= hunk.lines.length;
  }
  return kept;
}
