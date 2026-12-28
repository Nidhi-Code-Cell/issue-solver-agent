import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Me } from "./api/types";
import { LOCAL_ME, SIGNED_OUT_ME, jsonResponse, makeSummary, signedInMe } from "./test/fixtures";

/** What the fake server says to ``GET /auth/me``, one answer per call (the last one repeats). */
type Answer = Me | "network" | "garbage";

let answers: Answer[];
let runsStatus: number;
let logout: "ok" | "network" | "refused";
let calls: string[];
let fetchMock: ReturnType<typeof vi.fn>;

function nextAnswer(): Response {
  const answer = answers.length > 1 ? (answers.shift() as Answer) : (answers[0] as Answer);
  if (answer === "network") throw new TypeError("Failed to fetch");
  if (answer === "garbage") return new Response("<html>not json</html>", { status: 200 });
  return jsonResponse(200, answer);
}

beforeEach(() => {
  answers = [LOCAL_ME];
  runsStatus = 200;
  logout = "ok";
  calls = [];
  fetchMock = vi.fn(async (input: string, init?: RequestInit) => {
    const url = new URL(input);
    calls.push(`${init?.method ?? "GET"} ${url.pathname}`);
    if (url.pathname === "/auth/me") return nextAnswer();
    if (url.pathname === "/auth/logout" && init?.method === "POST") {
      if (logout === "network") throw new TypeError("Failed to fetch");
      if (logout === "refused") return jsonResponse(403, { detail: "This request did not come from the web app." });
      answers = [SIGNED_OUT_ME];
      return jsonResponse(200, { signed_out: true });
    }
    if (url.pathname === "/api/v1/runs") {
      return runsStatus === 200
        ? jsonResponse(200, { items: [makeSummary({ run_id: "a", issue_title: "Fix pagination" })], total: 1 })
        : jsonResponse(runsStatus, { detail: "Not signed in" });
    }
    return jsonResponse(404, { detail: "Not found" });
  });
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => vi.unstubAllGlobals());

function Where() {
  return <p data-testid="where">{useLocation().search}</p>;
}

function renderAt(path = "/") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
      <Where />
    </MemoryRouter>,
  );
}

const apiCalls = () => calls.filter((call) => call.includes("/api/v1/"));

describe("a server without sign-in (local mode)", () => {
  it("shows the app straight away, with no login screen and no user menu", async () => {
    renderAt();
    expect(await screen.findByText("Fix pagination")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Sign in with GitHub" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /account menu/i })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Solve a GitHub issue" })).toBeInTheDocument();
  });

  it("asks who is signed in exactly once", async () => {
    renderAt();
    await screen.findByText("Fix pagination");
    expect(calls.filter((call) => call.endsWith("/auth/me"))).toEqual(["GET /auth/me"]);
  });

  it("says it is checking before the first answer arrives", () => {
    fetchMock.mockImplementation(() => new Promise(() => undefined));
    renderAt();
    expect(screen.getByRole("status")).toHaveTextContent("Checking sign-in");
  });
});

describe("a server that needs sign-in, and a visitor who is not signed in", () => {
  beforeEach(() => {
    answers = [SIGNED_OUT_ME];
  });

  it("shows the login screen instead of the app", async () => {
    renderAt();
    expect(await screen.findByRole("heading", { name: "Sign in to continue" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Solve a GitHub issue" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /account menu/i })).not.toBeInTheDocument();
  });

  it("sends the browser to the API's sign-in address with a normal link", async () => {
    renderAt();
    const link = await screen.findByRole("link", { name: "Sign in with GitHub" });
    expect(link).toHaveAttribute("href", "http://localhost:8000/auth/login");
  });

  it("does not ask for any run data, whichever page was opened", async () => {
    renderAt("/runs/abc");
    await screen.findByRole("heading", { name: "Sign in to continue" });
    expect(apiCalls()).toEqual([]);
  });

  it("promises nothing it does not do: pull requests are opened as the user, nothing is merged", async () => {
    renderAt();
    expect(await screen.findByText(/your own GitHub account/)).toBeInTheDocument();
    expect(screen.getByText(/never merges anything for you/)).toBeInTheDocument();
  });
});

describe("a sign-in that did not finish", () => {
  beforeEach(() => {
    answers = [SIGNED_OUT_ME];
  });

  it.each([
    ["access_denied", /chose not to allow access/],
    ["invalid_state", /could not be verified/],
    ["github_error", /GitHub could not complete the sign-in/],
    ["not_allowed", /not on this server's list of allowed users/],
  ])("explains %s in plain words", async (code, words) => {
    renderAt(`/?login_error=${code}`);
    expect(await screen.findByRole("alert")).toHaveTextContent(words);
  });

  it.each(["something_new", "constructor", "__proto__", "", "<b>hi</b>", "%3Cscript%3E"])(
    "gives the general message for the unknown code %j, and never repeats it",
    async (code) => {
      renderAt(`/?login_error=${encodeURIComponent(code)}`);
      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("Sign-in did not finish. Please try again.");
      if (code) expect(alert).not.toHaveTextContent(code);
    },
  );

  it("takes the code out of the address once it has been read, and keeps the message", async () => {
    renderAt("/?login_error=access_denied&keep=1");
    expect(await screen.findByRole("alert")).toHaveTextContent(/chose not to allow access/);
    await waitFor(() => expect(screen.getByTestId("where")).toHaveTextContent("?keep=1"));
    expect(screen.getByTestId("where")).not.toHaveTextContent("login_error");
    expect(screen.getByRole("alert")).toBeInTheDocument();
  });

  it("shows no error when there was none", async () => {
    renderAt("/");
    await screen.findByRole("heading", { name: "Sign in to continue" });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("a signed-in user", () => {
  beforeEach(() => {
    answers = [signedInMe("octocat")];
  });

  it("sees the app and a menu named after their account", async () => {
    renderAt();
    expect(await screen.findByText("Fix pagination")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /account menu for octocat/i })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Sign in with GitHub" })).not.toBeInTheDocument();
  });

  it("opens the menu to show who they are and how to sign out", async () => {
    const user = userEvent.setup();
    renderAt();
    const toggle = await screen.findByRole("button", { name: /account menu for octocat/i });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const panel = screen.getByRole("region", { name: "Account" });
    expect(panel).toHaveTextContent("The Octocat");
    expect(panel).toHaveTextContent("@octocat");
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
  });

  it("closes the menu with Escape and puts focus back on its button", async () => {
    const user = userEvent.setup();
    renderAt();
    const toggle = await screen.findByRole("button", { name: /account menu/i });
    await user.click(toggle);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("region", { name: "Account" })).not.toBeInTheDocument();
    expect(toggle).toHaveFocus();
  });

  it("closes the menu when the user clicks elsewhere", async () => {
    const user = userEvent.setup();
    renderAt();
    await user.click(await screen.findByRole("button", { name: /account menu/i }));
    await user.click(screen.getByRole("heading", { name: "Solve a GitHub issue" }));
    expect(screen.queryByRole("region", { name: "Account" })).not.toBeInTheDocument();
  });

  it("shows GitHub's picture when it comes from GitHub", async () => {
    const { container } = renderAt();
    await screen.findByRole("button", { name: /account menu/i });
    const image = container.querySelector("img");
    expect(image?.getAttribute("src")).toBe("https://avatars.githubusercontent.com/u/583231?v=4");
    expect(image).toHaveAttribute("referrerpolicy", "no-referrer");
  });

  it.each([
    "https://evil.example/pic.png",
    "http://avatars.githubusercontent.com/u/1",
    "https://githubusercontent.com.evil.example/u/1",
    "javascript:alert(1)",
    "not a url",
  ])("never loads a picture from %s: it shows the initial instead", async (avatar) => {
    answers = [signedInMe("octocat", { avatar_url: avatar })];
    const { container } = renderAt();
    await screen.findByRole("button", { name: /account menu/i });
    expect(container.querySelector("img")).toBeNull();
    const badge = screen.getByRole("button", { name: /account menu/i }).querySelector('[aria-hidden="true"]');
    expect(badge).toHaveTextContent(/^o$/);
  });

  it("signs out, and is then shown the login screen", async () => {
    const user = userEvent.setup();
    renderAt();
    await user.click(await screen.findByRole("button", { name: /account menu/i }));
    await user.click(screen.getByRole("button", { name: "Sign out" }));

    expect(await screen.findByRole("heading", { name: "Sign in to continue" })).toBeInTheDocument();
    expect(calls).toContain("POST /auth/logout");
    expect(screen.queryByRole("button", { name: /account menu/i })).not.toBeInTheDocument();
    expect(screen.queryByText("Fix pagination")).not.toBeInTheDocument();
  });

  it("stays signed in and says so when signing out did not reach the server", async () => {
    const user = userEvent.setup();
    logout = "network";
    renderAt();
    await user.click(await screen.findByRole("button", { name: /account menu/i }));
    await user.click(screen.getByRole("button", { name: "Sign out" }));

    expect(await screen.findByText(/Cannot reach the Issue Solver API/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Sign in to continue" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeEnabled();
  });

  it("shows the server's reason when signing out is refused", async () => {
    const user = userEvent.setup();
    logout = "refused";
    renderAt();
    await user.click(await screen.findByRole("button", { name: /account menu/i }));
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByText("This request did not come from the web app.")).toBeInTheDocument();
  });

  it("cannot sign out twice at once", async () => {
    const user = userEvent.setup();
    renderAt();
    await user.click(await screen.findByRole("button", { name: /account menu/i }));
    const button = screen.getByRole("button", { name: "Sign out" });
    await user.dblClick(button);
    await screen.findByRole("heading", { name: "Sign in to continue" });
    expect(calls.filter((call) => call === "POST /auth/logout")).toHaveLength(1);
  });
});

describe("a session that ends while the app is open", () => {
  it("returns to the login screen instead of leaving a pile of error banners", async () => {
    answers = [signedInMe("octocat"), SIGNED_OUT_ME]; // signed in at first, expired by the next look
    runsStatus = 401;
    renderAt();
    expect(await screen.findByRole("heading", { name: "Sign in to continue" })).toBeInTheDocument();
    expect(screen.queryByText("Not signed in")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /account menu/i })).not.toBeInTheDocument();
  });

  it("stays on the app when the 401 turns out to be a passing problem", async () => {
    answers = [signedInMe("octocat")]; // the server still says this browser is signed in
    runsStatus = 401;
    renderAt();
    expect(await screen.findByRole("button", { name: /account menu/i })).toBeInTheDocument();
    await waitFor(() => expect(calls.filter((call) => call.endsWith("/auth/me")).length).toBeGreaterThan(1));
    expect(screen.queryByRole("heading", { name: "Sign in to continue" })).not.toBeInTheDocument();
  });
});

describe("when sign-in cannot be checked", () => {
  it("says the server cannot be reached, with a retry, instead of showing a login screen", async () => {
    answers = ["network"];
    renderAt();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Cannot reach the Issue Solver API");
    expect(screen.queryByRole("link", { name: "Sign in with GitHub" })).not.toBeInTheDocument();
    expect(apiCalls()).toEqual([]);
  });

  it("recovers when the retry works", async () => {
    const user = userEvent.setup();
    answers = ["network", LOCAL_ME];
    renderAt();
    await screen.findByRole("alert");
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Fix pagination")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("does not guess when the answer is not what a server of ours would say", async () => {
    answers = ["garbage"];
    renderAt();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Sign in with GitHub" })).not.toBeInTheDocument();
    expect(apiCalls()).toEqual([]);
  });

  it("treats an unknown mode as unreadable rather than as signed in", async () => {
    answers = [{ mode: "saml", authenticated: true, user: null } as unknown as Me];
    renderAt();
    expect(await screen.findByRole("alert")).toHaveTextContent(/does not understand/);
    expect(apiCalls()).toEqual([]);
  });
});
