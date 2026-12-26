import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import * as client from "../api/client";
import { ApiError } from "../api/client";
import { CancelButton } from "./CancelButton";

let cancelRun: MockInstance<typeof client.cancelRun>;

beforeEach(() => {
  cancelRun = vi.spyOn(client, "cancelRun");
});

afterEach(() => cancelRun.mockRestore());

describe("CancelButton", () => {
  it("only offers to cancel at first, and asks before doing it", async () => {
    const user = userEvent.setup();
    render(<CancelButton runId="r1" onDone={vi.fn()} />);
    expect(screen.queryByRole("group", { name: "Confirm cancel" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel run" }));
    expect(screen.getByRole("group", { name: "Confirm cancel" })).toBeInTheDocument();
    expect(cancelRun).not.toHaveBeenCalled();
  });

  it("goes back to the single button when the user changes their mind", async () => {
    const user = userEvent.setup();
    render(<CancelButton runId="r1" onDone={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Cancel run" }));
    await user.click(screen.getByRole("button", { name: "Keep running" }));
    expect(screen.getByRole("button", { name: "Cancel run" })).toBeInTheDocument();
    expect(cancelRun).not.toHaveBeenCalled();
  });

  it("cancels the right run and tells the page to refresh", async () => {
    const user = userEvent.setup();
    const onDone = vi.fn();
    cancelRun.mockResolvedValue({ run_id: "r1", status: "cancelled" });
    render(<CancelButton runId="r1" onDone={onDone} />);
    await user.click(screen.getByRole("button", { name: "Cancel run" }));
    await user.click(screen.getByRole("button", { name: "Yes, cancel" }));
    await waitFor(() => expect(onDone).toHaveBeenCalledOnce());
    expect(cancelRun).toHaveBeenCalledExactlyOnceWith("r1");
  });

  it("sends only one request however often it is clicked", async () => {
    const user = userEvent.setup();
    let finish: () => void = () => {};
    cancelRun.mockImplementation(
      () => new Promise((resolve) => (finish = () => resolve({ run_id: "r1", status: "cancelled" }))),
    );
    const onDone = vi.fn();
    render(<CancelButton runId="r1" onDone={onDone} />);
    await user.click(screen.getByRole("button", { name: "Cancel run" }));
    await user.click(screen.getByRole("button", { name: "Yes, cancel" }));
    expect(await screen.findByRole("button", { name: "Cancelling…" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Keep running" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Cancelling…" }));
    finish();
    await waitFor(() => expect(onDone).toHaveBeenCalledOnce());
    expect(cancelRun).toHaveBeenCalledTimes(1);
  });

  it("ignores a second click that lands before the page has re-rendered", async () => {
    const user = userEvent.setup();
    cancelRun.mockImplementation(() => new Promise(() => {}));
    render(<CancelButton runId="r1" onDone={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Cancel run" }));
    const yes = screen.getByRole("button", { name: "Yes, cancel" });

    // Both clicks are delivered in the same instant, before React can disable the button.
    act(() => {
      yes.click();
      yes.click();
    });

    expect(cancelRun).toHaveBeenCalledTimes(1);
  });

  it("shows the server's reason and refreshes when the run had already moved on (409)", async () => {
    const user = userEvent.setup();
    const onDone = vi.fn();
    cancelRun.mockImplementation(() =>
      Promise.reject(new ApiError("conflict", "Run is 'completed' and can no longer be cancelled", 409)),
    );
    render(<CancelButton runId="r1" onDone={onDone} />);
    await user.click(screen.getByRole("button", { name: "Cancel run" }));
    await user.click(screen.getByRole("button", { name: "Yes, cancel" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("can no longer be cancelled");
    expect(onDone).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: "Cancel run" })).toBeInTheDocument();
  });

  it("keeps the confirmation open and does not refresh after a network error, so the user can retry", async () => {
    const user = userEvent.setup();
    const onDone = vi.fn();
    cancelRun.mockImplementation(() => Promise.reject(new ApiError("network", "Cannot reach the API.")));
    render(<CancelButton runId="r1" onDone={onDone} />);
    await user.click(screen.getByRole("button", { name: "Cancel run" }));
    await user.click(screen.getByRole("button", { name: "Yes, cancel" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Cannot reach the API.");
    expect(onDone).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Yes, cancel" })).toBeEnabled();
  });

  it("clears an old error when the user backs out", async () => {
    const user = userEvent.setup();
    cancelRun.mockImplementation(() => Promise.reject(new ApiError("network", "Cannot reach the API.")));
    render(<CancelButton runId="r1" onDone={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Cancel run" }));
    await user.click(screen.getByRole("button", { name: "Yes, cancel" }));
    await screen.findByRole("alert");
    await user.click(screen.getByRole("button", { name: "Keep running" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
