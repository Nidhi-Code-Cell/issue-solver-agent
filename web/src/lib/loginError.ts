/**
 * What to tell someone whose sign-in did not finish.
 *
 * The API sends the browser back with ``?login_error=<code>``. Only the codes below are ever
 * produced; anything else (a hand-edited address) gets the general message. The value from the
 * address is never shown, so it cannot be used to put words on the page.
 */

// A Map, not an object: ``constructor`` or ``__proto__`` must not find anything.
const MESSAGES = new Map<string, string>([
  [
    "access_denied",
    "You chose not to allow access on GitHub, so you were not signed in. " +
      "Choose Sign in again and select Authorize to continue.",
  ],
  [
    "invalid_state",
    "That sign-in could not be verified. It may have taken too long, or been started in another " +
      "tab or browser. Please start again.",
  ],
  ["github_error", "GitHub could not complete the sign-in. Please try again in a moment."],
  [
    "not_allowed",
    "This GitHub account is not on this server's list of allowed users. " +
      "Ask the person who runs it to add you.",
  ],
]);

const GENERAL = "Sign-in did not finish. Please try again.";

/** The sentence for a ``login_error`` value, or ``null`` when there was no error. */
export function describeLoginError(code: string | null): string | null {
  if (code === null) return null;
  return MESSAGES.get(code) ?? GENERAL;
}
