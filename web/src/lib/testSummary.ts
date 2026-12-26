/**
 * The one line that says how the tests went, e.g. ``3 passed in 0.05s``: the last non-empty line of
 * the log, without the ``====`` padding pytest puts around it. Empty when there is no log.
 */
export function testSummary(output: string | null): string {
  if (!output) return "";
  const lines = output
    .split("\n")
    .map((line) => line.replace(/^[=\s-]+|[=\s-]+$/g, ""))
    .filter((line) => line.length > 0);
  return lines.at(-1) ?? "";
}
