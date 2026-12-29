import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../api/client";
import { SubmitCard } from "./SubmitCard";

const createRun = vi.spyOn(client, "createRun");

beforeEach(() => {
  createRun.mockReset();
});

async function openAdvanced() {
  const user = userEvent.setup();
  render(<SubmitCard onCreated={vi.fn()} />);
  await user.click(screen.getByRole("button", { name: /advanced options/i }));
  return user;
}

const picker = () => screen.getByLabelText("What kind of project is it?") as HTMLSelectElement;

describe("the project-type guide in the advanced options", () => {
  it("is there, and starts on Python because that is what the fields already hold", async () => {
    await openAdvanced();
    expect(picker()).toHaveValue("python");
    expect(screen.getByText(/tests use pytest and only Python's built-in libraries/)).toBeInTheDocument();
    expect(screen.getByText(/Works with the standard setup/)).toBeInTheDocument();
  });

  it("lists the four setups, in plain words", async () => {
    await openAdvanced();
    const names = within(picker()).getAllByRole("option").map((option) => option.textContent);
    expect(names).toEqual([
      "Python project (pytest)",
      "Python with extra packages (requirements.txt)",
      "Node.js (npm)",
      "No tests (docs, README or configuration)",
    ]);
  });

  it("fills the three fields when Node is picked", async () => {
    const user = await openAdvanced();
    await user.selectOptions(picker(), "node");
    expect(screen.getByLabelText("Test command")).toHaveValue("npm test");
    expect(screen.getByLabelText(/Sandbox image/)).toHaveValue("node:20-slim");
    expect(screen.getByLabelText(/Setup command/)).toHaveValue("npm ci");
  });

  it("says what the server must allow for Node, including the lock file", async () => {
    const user = await openAdvanced();
    await user.selectOptions(picker(), "node");
    expect(screen.getByText("The server needs")).toBeInTheDocument();
    expect(screen.getByText(/node:20-slim must be allowed/)).toBeInTheDocument();
    expect(screen.getByText(/package-lock\.json/)).toBeInTheDocument();
    expect(screen.queryByText(/Works with the standard setup/)).not.toBeInTheDocument();
  });

  it("fills Python packages the way the README says", async () => {
    const user = await openAdvanced();
    await user.selectOptions(picker(), "python-packages");
    expect(screen.getByLabelText("Test command")).toHaveValue("env PYTHONPATH=.deps pytest");
    expect(screen.getByLabelText(/Sandbox image/)).toHaveValue("");
    expect(screen.getByLabelText(/Setup command/)).toHaveValue("pip install --target .deps -r requirements.txt");
  });

  it("warns that echo ok tests nothing", async () => {
    const user = await openAdvanced();
    await user.selectOptions(picker(), "no-tests");
    expect(screen.getByLabelText("Test command")).toHaveValue("echo ok");
    expect(screen.getByText(/Nothing is really tested/)).toBeInTheDocument();
  });

  it("goes back to the plain Python setup, clearing what the others filled in", async () => {
    const user = await openAdvanced();
    await user.selectOptions(picker(), "node");
    await user.selectOptions(picker(), "python");
    expect(screen.getByLabelText("Test command")).toHaveValue("pytest");
    expect(screen.getByLabelText(/Sandbox image/)).toHaveValue("");
    expect(screen.getByLabelText(/Setup command/)).toHaveValue("");
  });

  it("leaves the retries alone when a preset is picked", async () => {
    const user = await openAdvanced();
    await user.clear(screen.getByLabelText("Max retries"));
    await user.type(screen.getByLabelText("Max retries"), "7");
    await user.selectOptions(picker(), "node");
    expect(screen.getByLabelText("Max retries")).toHaveValue("7");
  });

  it("leaves the repository and issue alone when a preset is picked", async () => {
    const user = userEvent.setup();
    render(<SubmitCard onCreated={vi.fn()} />);
    await user.type(screen.getByLabelText("GitHub repository"), "octocat/hello");
    await user.type(screen.getByLabelText("Issue #"), "9");
    await user.click(screen.getByRole("button", { name: /advanced options/i }));
    await user.selectOptions(picker(), "node");
    expect(screen.getByLabelText("GitHub repository")).toHaveValue("octocat/hello");
    expect(screen.getByLabelText("Issue #")).toHaveValue("9");
  });

  it("says 'Custom' as soon as a field is edited by hand, instead of claiming a preset", async () => {
    const user = await openAdvanced();
    await user.selectOptions(picker(), "node");
    await user.clear(screen.getByLabelText(/Setup command/));
    await user.type(screen.getByLabelText(/Setup command/), "npm install");
    expect(picker()).toHaveValue("custom");
    expect(screen.getByRole("option", { name: /Custom/ })).toBeInTheDocument();
    expect(screen.getByText(/You are using your own values/)).toBeInTheDocument();
    expect(screen.queryByText(/The server needs/)).not.toBeInTheDocument();
  });

  it("snaps back to a preset when the typed values match one exactly", async () => {
    const user = await openAdvanced();
    await user.clear(screen.getByLabelText("Test command"));
    await user.type(screen.getByLabelText("Test command"), "echo ok");
    expect(picker()).toHaveValue("no-tests");
  });

  it("does not offer 'Custom' while a preset matches", async () => {
    await openAdvanced();
    expect(screen.queryByRole("option", { name: /Custom/ })).not.toBeInTheDocument();
  });

  it("clears an error shown on a field the preset has just replaced", async () => {
    const user = await openAdvanced();
    await user.clear(screen.getByLabelText(/Sandbox image/));
    await user.type(screen.getByLabelText(/Sandbox image/), "Bad Image!");
    await user.type(screen.getByLabelText("GitHub repository"), "octocat/hello");
    await user.type(screen.getByLabelText("Issue #"), "3");
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));
    expect(screen.getByText(/does not look like a Docker image name/)).toBeInTheDocument();
    await user.selectOptions(picker(), "node");
    expect(screen.queryByText(/does not look like a Docker image name/)).not.toBeInTheDocument();
  });

  it("sends exactly what the preset describes when the form is submitted", async () => {
    const user = await openAdvanced();
    createRun.mockResolvedValue({
      run_id: "r1",
      status: "queued",
      repo_url: "https://github.com/octocat/hello",
      issue_number: 12,
      created_at: "2026-01-01T00:00:00Z",
    });
    await user.type(screen.getByLabelText("GitHub repository"), "octocat/hello");
    await user.type(screen.getByLabelText("Issue #"), "12");
    await user.selectOptions(picker(), "node");
    await user.click(screen.getByRole("button", { name: "Solve Issue" }));
    expect(createRun).toHaveBeenCalledExactlyOnceWith({
      repo_url: "https://github.com/octocat/hello",
      issue_number: 12,
      test_command: "npm test",
      sandbox_image: "node:20-slim",
      setup_command: "npm ci",
    });
  });
});

describe("the 'Using another language?' guide", () => {
  it("is closed until asked for", async () => {
    await openAdvanced();
    const details = screen.getByText("Using another language?").closest("details");
    expect(details).not.toHaveAttribute("open");
  });

  it("lists the other languages and is honest that they are untested", async () => {
    const user = await openAdvanced();
    await user.click(screen.getByText("Using another language?"));
    for (const name of ["Go", "Rust", "Ruby", "PHP", ".NET", "Java (Maven or Gradle)"]) {
      expect(screen.getByText(name)).toBeInTheDocument();
    }
    expect(screen.getByText("not been tested")).toBeInTheDocument();
    expect(screen.getByText(/Not supported yet/)).toBeInTheDocument();
  });

  it("never changes the fields: it is something to read, not to click", async () => {
    const user = await openAdvanced();
    await user.click(screen.getByText("Using another language?"));
    expect(screen.getByLabelText("Test command")).toHaveValue("pytest");
    expect(screen.getByLabelText(/Sandbox image/)).toHaveValue("");
  });
});
