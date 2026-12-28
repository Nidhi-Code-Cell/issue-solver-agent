import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import * as client from "../api/client";
import { ApiError } from "../api/client";
import { AuthProvider } from "../auth/AuthContext";
import { MAX_COMMENT_CHARS } from "../lib/reviewer";
import { LOCAL_ME, makeDetail, signedInMe } from "../test/fixtures";
import { DecisionBar } from "./DecisionBar";

const RUN = makeDetail({ status: "awaiting_approval", run_id: "abcdef12-0000-0000-0000-000000000000", issue_number: 42 });
const OK = { run_id: RUN.run_id, status: "completed", branch_name: "b", pr_url: "https://github.com/o/r/pull/1", error_message: null };

let decideRun: MockInstance<typeof client.decideRun>;

beforeEach(() => {
  window.localStorage.clear();
  decideRun = vi.spyOn(client, "decideRun");
});

afterEach(() => decideRun.mockRestore());

async function fill(user: ReturnType<typeof userEvent.setup>, name = "alice", comment = "") {
  await user.type(screen.getByLabelText("Your name"), name);
  if (comment) await user.type(screen.getByLabelText("Comment (optional)"), comment);
}

describe("DecisionBar: the form", () => {
  it("offers both decisions, and does nothing until one is chosen", () => {
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Approve & open PR" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reject" })).toBeInTheDocument();
    expect(decideRun).not.toHaveBeenCalled();
  });

  it("starts with the name used last time", () => {
    window.localStorage.setItem("issueSolver.reviewer", "alice");
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    expect(screen.getByLabelText("Your name")).toHaveValue("alice");
  });

  it("asks for a name before it asks for confirmation", async () => {
    const user = userEvent.setup();
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    expect(screen.getByText(/Enter your name/)).toBeInTheDocument();
    expect(screen.getByLabelText("Your name")).toHaveAttribute("aria-invalid", "true");
    expect(screen.queryByRole("group", { name: "Confirm approval" })).not.toBeInTheDocument();
    expect(decideRun).not.toHaveBeenCalled();
  });

  it("clears the name error as soon as the user types", async () => {
    const user = userEvent.setup();
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Reject" }));
    await user.type(screen.getByLabelText("Your name"), "a");
    expect(screen.queryByText(/Enter your name/)).not.toBeInTheDocument();
  });

  it("refuses a comment the server would refuse", async () => {
    const user = userEvent.setup();
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await user.type(screen.getByLabelText("Your name"), "alice");
    await user.click(screen.getByLabelText("Comment (optional)"));
    await user.paste("x".repeat(MAX_COMMENT_CHARS + 1));
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    expect(screen.getByText(`Use at most ${MAX_COMMENT_CHARS} characters.`)).toBeInTheDocument();
    expect(decideRun).not.toHaveBeenCalled();
  });
});

describe("DecisionBar: approving", () => {
  it("asks first, saying what will be pushed and that it is never merged", async () => {
    const user = userEvent.setup();
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));

    const confirm = screen.getByRole("group", { name: "Confirm approval" });
    expect(confirm).toHaveTextContent("fix/issue-42-abcdef12");
    expect(confirm).toHaveTextContent("octocat/hello");
    expect(confirm).toHaveTextContent("never merged for you");
    expect(decideRun).not.toHaveBeenCalled();
  });

  it("sends the approval with the name and comment, then reports the decision", async () => {
    const user = userEvent.setup();
    const onDecided = vi.fn();
    decideRun.mockResolvedValue(OK);
    render(<DecisionBar run={RUN} onDecided={onDecided} />);
    await fill(user, "alice", "Looks clean.");
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    await user.click(screen.getByRole("button", { name: "Yes, approve and open the PR" }));

    await waitFor(() => expect(onDecided).toHaveBeenCalledOnce());
    expect(decideRun).toHaveBeenCalledExactlyOnceWith(RUN.run_id, {
      approved: true,
      reviewer: "alice",
      comment: "Looks clean.",
    });
    expect(screen.getByText("Decision sent. Updating this page…")).toBeInTheDocument();
  });

  it("leaves the comment out when it is blank, and trims the name", async () => {
    const user = userEvent.setup();
    decideRun.mockResolvedValue(OK);
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await fill(user, "  alice  ", "   ");
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    await user.click(screen.getByRole("button", { name: "Yes, approve and open the PR" }));

    await waitFor(() => expect(decideRun).toHaveBeenCalled());
    expect(decideRun).toHaveBeenCalledWith(RUN.run_id, { approved: true, reviewer: "alice" });
  });

  it("remembers the name for next time", async () => {
    const user = userEvent.setup();
    decideRun.mockResolvedValue(OK);
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await fill(user, "alice");
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    await user.click(screen.getByRole("button", { name: "Yes, approve and open the PR" }));
    await waitFor(() => expect(window.localStorage.getItem("issueSolver.reviewer")).toBe("alice"));
  });

  it("goes back from the confirmation without sending anything", async () => {
    const user = userEvent.setup();
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    await user.click(screen.getByRole("button", { name: "Go back" }));
    expect(screen.getByRole("button", { name: "Approve & open PR" })).toBeInTheDocument();
    expect(decideRun).not.toHaveBeenCalled();
  });

  it("locks the form while confirming, so the answer being confirmed cannot change", async () => {
    const user = userEvent.setup();
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    expect(screen.getByLabelText("Your name")).toBeDisabled();
    expect(screen.getByLabelText("Comment (optional)")).toBeDisabled();
  });

  it("shows that it is working, and offers nothing else to click, while the pull request is opened", async () => {
    const user = userEvent.setup();
    decideRun.mockImplementation(() => new Promise(() => {}));
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    await user.click(screen.getByRole("button", { name: "Yes, approve and open the PR" }));

    expect(await screen.findByRole("status")).toHaveTextContent("Pushing the branch and opening the pull request");
    expect(screen.queryByRole("button", { name: /Approve|Reject|Yes/ })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Your name")).toBeDisabled();
  });

  it("sends only one request even if the button is clicked twice in the same instant", async () => {
    const user = userEvent.setup();
    decideRun.mockImplementation(() => new Promise(() => {}));
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    const yes = screen.getByRole("button", { name: "Yes, approve and open the PR" });

    act(() => {
      yes.click();
      yes.click();
    });

    expect(decideRun).toHaveBeenCalledTimes(1);
  });
});

describe("DecisionBar: rejecting", () => {
  it("asks first, saying that nothing is pushed", async () => {
    const user = userEvent.setup();
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Reject" }));
    expect(screen.getByRole("group", { name: "Confirm rejection" })).toHaveTextContent("Nothing is pushed");
    expect(decideRun).not.toHaveBeenCalled();
  });

  it("sends the rejection with the reason", async () => {
    const user = userEvent.setup();
    const onDecided = vi.fn();
    decideRun.mockResolvedValue({ ...OK, status: "rejected", pr_url: null, branch_name: null });
    render(<DecisionBar run={RUN} onDecided={onDecided} />);
    await fill(user, "bob", "Changes unrelated files");
    await user.click(screen.getByRole("button", { name: "Reject" }));
    await user.click(screen.getByRole("button", { name: "Yes, reject it" }));

    await waitFor(() => expect(onDecided).toHaveBeenCalledOnce());
    expect(decideRun).toHaveBeenCalledExactlyOnceWith(RUN.run_id, {
      approved: false,
      reviewer: "bob",
      comment: "Changes unrelated files",
    });
  });

  it("says it is rejecting, not pushing", async () => {
    const user = userEvent.setup();
    decideRun.mockImplementation(() => new Promise(() => {}));
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Reject" }));
    await user.click(screen.getByRole("button", { name: "Yes, reject it" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Rejecting the change");
  });
});

describe("DecisionBar: when the server says no", () => {
  async function approve(user: ReturnType<typeof userEvent.setup>) {
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    await user.click(screen.getByRole("button", { name: "Yes, approve and open the PR" }));
  }

  it("shows a complaint about the name next to the name", async () => {
    const user = userEvent.setup();
    decideRun.mockImplementation(() =>
      Promise.reject(new ApiError("validation", "reviewer: too short", 422, { reviewer: "Too short." })),
    );
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await approve(user);
    expect(await screen.findByText("Too short.")).toBeInTheDocument();
    expect(screen.getByLabelText("Your name")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("button", { name: "Approve & open PR" })).toBeInTheDocument();
  });

  it("shows a general validation message in a banner", async () => {
    const user = userEvent.setup();
    decideRun.mockImplementation(() => Promise.reject(new ApiError("validation", "Something is wrong.", 422)));
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await approve(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("Something is wrong.");
  });

  it("shows the server's words for a run that was already decided, and refreshes the page", async () => {
    const user = userEvent.setup();
    const onDecided = vi.fn();
    decideRun.mockImplementation(() =>
      Promise.reject(new ApiError("conflict", "Run is 'completed', not awaiting approval", 409)),
    );
    render(<DecisionBar run={RUN} onDecided={onDecided} />);
    await approve(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("not awaiting approval");
    expect(onDecided).toHaveBeenCalledOnce();
  });

  it("refreshes after a missing run too", async () => {
    const user = userEvent.setup();
    const onDecided = vi.fn();
    decideRun.mockImplementation(() => Promise.reject(new ApiError("not_found", "Run not found", 404)));
    render(<DecisionBar run={RUN} onDecided={onDecided} />);
    await approve(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("Run not found");
    expect(onDecided).toHaveBeenCalledOnce();
  });

  it.each([
    ["a lost connection", new ApiError("network", "Cannot reach the Issue Solver API.")],
    ["a server error", new ApiError("server", "The server returned an error (500).", 500)],
  ])("does not claim failure after %s: the decision may have gone through", async (_label, failure) => {
    const user = userEvent.setup();
    const onDecided = vi.fn();
    decideRun.mockImplementation(() => Promise.reject(failure));
    render(<DecisionBar run={RUN} onDecided={onDecided} />);
    await approve(user);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("may still have gone through");
    expect(alert).toHaveTextContent("Sending it again is safe");
    expect(onDecided).toHaveBeenCalledOnce(); // the page checks what really happened
    expect(screen.getByRole("button", { name: "Approve & open PR" })).toBeInTheDocument();
  });

  it("lets the user try again after an error", async () => {
    const user = userEvent.setup();
    decideRun.mockImplementationOnce(() => Promise.reject(new ApiError("network", "offline")));
    decideRun.mockResolvedValue(OK);
    render(<DecisionBar run={RUN} onDecided={vi.fn()} />);
    await approve(user);
    await screen.findByRole("alert");
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    await user.click(screen.getByRole("button", { name: "Yes, approve and open the PR" }));
    await waitFor(() => expect(decideRun).toHaveBeenCalledTimes(2));
  });
});

describe("DecisionBar: who is deciding", () => {
  let getMe: MockInstance<typeof client.getMe>;

  beforeEach(() => {
    getMe = vi.spyOn(client, "getMe");
  });
  afterEach(() => getMe.mockRestore());

  function renderWithAuth() {
    return render(
      <AuthProvider>
        <DecisionBar run={RUN} onDecided={vi.fn()} />
      </AuthProvider>,
    );
  }

  it("says which account is deciding, and asks for no name, when the user is signed in", async () => {
    getMe.mockResolvedValue(signedInMe("octocat"));
    renderWithAuth();
    expect(await screen.findByText("Approving as @octocat")).toBeInTheDocument();
    expect(screen.queryByLabelText("Your name")).not.toBeInTheDocument();
  });

  it("sends the signed-in login as the reviewer, and lets an approval through without a typed name", async () => {
    const user = userEvent.setup();
    getMe.mockResolvedValue(signedInMe("octocat"));
    decideRun.mockResolvedValue(OK);
    renderWithAuth();
    await screen.findByText("Approving as @octocat");
    await user.click(screen.getByRole("button", { name: "Approve & open PR" }));
    await user.click(screen.getByRole("button", { name: "Yes, approve and open the PR" }));
    expect(decideRun).toHaveBeenCalledExactlyOnceWith(RUN.run_id, { approved: true, reviewer: "octocat" });
  });

  it("does not remember the login as a typed name for later", async () => {
    const user = userEvent.setup();
    getMe.mockResolvedValue(signedInMe("octocat"));
    decideRun.mockResolvedValue(OK);
    renderWithAuth();
    await screen.findByText("Approving as @octocat");
    await user.click(screen.getByRole("button", { name: "Reject" }));
    await user.click(screen.getByRole("button", { name: "Yes, reject it" }));
    await waitFor(() => expect(decideRun).toHaveBeenCalled());
    expect(window.localStorage.getItem("issueSolver.reviewer")).toBeNull();
  });

  it("still asks for a name on a server without sign-in", async () => {
    getMe.mockResolvedValue(LOCAL_ME);
    renderWithAuth();
    expect(await screen.findByLabelText("Your name")).toBeInTheDocument();
    expect(screen.queryByText(/Approving as/)).not.toBeInTheDocument();
  });
});
