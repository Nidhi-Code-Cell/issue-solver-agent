import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../api/client";
import { SubmitCard } from "./SubmitCard";

const createRun = vi.spyOn(client, "createRun");

beforeEach(() => {
  createRun.mockReset();
});

async function fillValid(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText("GitHub repository"), "https://github.com/octocat/hello");
  await user.type(screen.getByLabelText("Issue #"), "42");
}

describe("SubmitCard", () => {
  it("starts with only the essential fields; advanced options are hidden", () => {
    render(<SubmitCard onCreated={vi.fn()} />);
    expect(screen.getByLabelText("GitHub repository")).toBeInTheDocument();
    expect(screen.getByLabelText("Issue #")).toBeInTheDocument();
    expect(screen.queryByLabelText("Test command")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /advanced options/i })).toHaveAttribute("aria-expanded", "false");
  });

  it("opens and closes the advanced options with sensible defaults", async () => {
    const user = userEvent.setup();
    render(<SubmitCard onCreated={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: /advanced options/i }));
    expect(screen.getByLabelText("Test command")).toHaveValue("pytest");
    expect(screen.getByLabelText("Max retries")).toHaveValue("3");
    expect(screen.getByLabelText(/Sandbox image/)).toHaveValue("");
    expect(screen.getByLabelText(/Setup command/)).toHaveValue("");
    await user.click(screen.getByRole("button", { name: /hide advanced options/i }));
    expect(screen.queryByLabelText("Test command")).not.toBeInTheDocument();
  });

  it("explains missing input next to the fields and does not call the API", async () => {
    const user = userEvent.setup();
    render(<SubmitCard onCreated={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));
    expect(screen.getByText(/Enter the repository/)).toBeInTheDocument();
    expect(screen.getByText("Enter the issue number.")).toBeInTheDocument();
    expect(screen.getByLabelText("GitHub repository")).toHaveAttribute("aria-invalid", "true");
    expect(createRun).not.toHaveBeenCalled();
  });

  it("clears a field's error as soon as the user edits it", async () => {
    const user = userEvent.setup();
    render(<SubmitCard onCreated={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));
    await user.type(screen.getByLabelText("Issue #"), "4");
    expect(screen.queryByText("Enter the issue number.")).not.toBeInTheDocument();
  });

  it("sends a minimal request for the default form and reports the new run", async () => {
    const user = userEvent.setup();
    const onCreated = vi.fn();
    createRun.mockResolvedValue({
      run_id: "r-1",
      status: "queued",
      repo_url: "https://github.com/octocat/hello",
      issue_number: 42,
      created_at: "2026-12-26T10:00:00Z",
    });
    render(<SubmitCard onCreated={onCreated} />);
    await fillValid(user);
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith("r-1"));
    expect(createRun).toHaveBeenCalledWith({ repo_url: "https://github.com/octocat/hello", issue_number: 42 });
  });

  it("sends the advanced values the user changed", async () => {
    const user = userEvent.setup();
    createRun.mockResolvedValue({ run_id: "r-2", status: "queued", repo_url: "", issue_number: 1, created_at: "" });
    render(<SubmitCard onCreated={vi.fn()} />);
    await fillValid(user);
    await user.click(screen.getByRole("button", { name: /advanced options/i }));
    await user.clear(screen.getByLabelText("Test command"));
    await user.type(screen.getByLabelText("Test command"), "echo ok");
    await user.clear(screen.getByLabelText("Max retries"));
    await user.type(screen.getByLabelText("Max retries"), "1");
    await user.type(screen.getByLabelText(/Sandbox image/), "node:20-slim");
    await user.type(screen.getByLabelText(/Setup command/), "npm install");
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));

    await waitFor(() => expect(createRun).toHaveBeenCalled());
    expect(createRun).toHaveBeenCalledWith({
      repo_url: "https://github.com/octocat/hello",
      issue_number: 42,
      test_command: "echo ok",
      max_retries: 1,
      sandbox_image: "node:20-slim",
      setup_command: "npm install",
    });
  });

  it("fills both fields when an issue link is pasted", async () => {
    const user = userEvent.setup();
    render(<SubmitCard onCreated={vi.fn()} />);
    await user.click(screen.getByLabelText("GitHub repository"));
    await user.paste("https://github.com/octocat/hello/issues/17");
    expect(screen.getByLabelText("GitHub repository")).toHaveValue("https://github.com/octocat/hello");
    expect(screen.getByLabelText("Issue #")).toHaveValue("17");
  });

  it("accepts owner/repo shorthand", async () => {
    const user = userEvent.setup();
    createRun.mockResolvedValue({ run_id: "r-3", status: "queued", repo_url: "", issue_number: 1, created_at: "" });
    render(<SubmitCard onCreated={vi.fn()} />);
    await user.type(screen.getByLabelText("GitHub repository"), "octocat/hello");
    await user.type(screen.getByLabelText("Issue #"), "5");
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));
    await waitFor(() => expect(createRun).toHaveBeenCalledWith({ repo_url: "https://github.com/octocat/hello", issue_number: 5 }));
  });

  it("shows the API's complaint next to the right field", async () => {
    const user = userEvent.setup();
    createRun.mockRejectedValue(
      new client.ApiError("validation", "repo_url: Invalid repository URL", 422, { repo_url: "Invalid repository URL" }),
    );
    render(<SubmitCard onCreated={vi.fn()} />);
    await fillValid(user);
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));
    expect(await screen.findByText("Invalid repository URL")).toBeInTheDocument();
    expect(screen.getByLabelText("GitHub repository")).toHaveAttribute("aria-invalid", "true");
  });

  it("opens the advanced section when the API complains about a field in it", async () => {
    const user = userEvent.setup();
    createRun.mockRejectedValue(
      new client.ApiError("validation", "sandbox_image: not allowed", 422, { sandbox_image: "not allowed" }),
    );
    render(<SubmitCard onCreated={vi.fn()} />);
    await fillValid(user);
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));
    expect(await screen.findByText("not allowed")).toBeInTheDocument();
    expect(screen.getByLabelText(/Sandbox image/)).toBeInTheDocument();
  });

  it("shows a message that belongs to no field in a banner", async () => {
    const user = userEvent.setup();
    createRun.mockRejectedValue(
      new client.ApiError("validation", "setup_command is disabled on this server.", 422),
    );
    render(<SubmitCard onCreated={vi.fn()} />);
    await fillValid(user);
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("setup_command is disabled on this server.");
  });

  it("shows a network failure in a banner and lets the user try again", async () => {
    const user = userEvent.setup();
    createRun.mockRejectedValueOnce(new client.ApiError("network", "Cannot reach the Issue Solver API."));
    render(<SubmitCard onCreated={vi.fn()} />);
    await fillValid(user);
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Cannot reach");
    expect(screen.getByRole("button", { name: "Solve Issue" })).toBeEnabled();
  });

  it("explains a run quota in the server's own words, and lets the user try again later", async () => {
    const user = userEvent.setup();
    const message =
      "You already have 2 runs in progress, which is the limit (2). Wait for one to finish, or cancel one.";
    createRun.mockRejectedValueOnce(new client.ApiError("rate_limited", message, 429));
    render(<SubmitCard onCreated={vi.fn()} />);
    await fillValid(user);
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(screen.getByRole("button", { name: "Solve Issue" })).toBeEnabled();
  });

  it("does not blame a field when the server refuses for being busy", async () => {
    const user = userEvent.setup();
    createRun.mockRejectedValueOnce(
      new client.ApiError("rate_limited", "The server is busy. Try again in a few minutes.", 429),
    );
    render(<SubmitCard onCreated={vi.fn()} />);
    await fillValid(user);
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));
    await screen.findByRole("alert");
    expect(screen.queryByText(/is not valid|must be/i)).not.toBeInTheDocument();
  });

  it("ignores a second submit that lands before the page has re-rendered", async () => {
    const user = userEvent.setup();
    createRun.mockImplementation(() => new Promise(() => {}));
    render(<SubmitCard onCreated={vi.fn()} />);
    await fillValid(user);
    const button = screen.getByRole("button", { name: "Solve Issue" });

    act(() => {
      button.click();
      button.click();
    });

    expect(createRun).toHaveBeenCalledTimes(1);
  });

  it("disables the button while sending and sends only once for repeated clicks", async () => {
    const user = userEvent.setup();
    let finish: (value: client.ApiError | undefined) => void = () => {};
    createRun.mockImplementation(
      () =>
        new Promise((resolve, reject) => {
          finish = (error) =>
            error
              ? reject(error)
              : resolve({ run_id: "r-4", status: "queued", repo_url: "", issue_number: 1, created_at: "" });
        }),
    );
    const onCreated = vi.fn();
    render(<SubmitCard onCreated={onCreated} />);
    await fillValid(user);
    const button = screen.getByRole("button", { name: "Solve Issue" });
    await user.click(button);
    expect(await screen.findByRole("button", { name: "Starting…" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Starting…" }));
    finish(undefined);
    await waitFor(() => expect(onCreated).toHaveBeenCalledTimes(1));
    expect(createRun).toHaveBeenCalledTimes(1);
  });
});
