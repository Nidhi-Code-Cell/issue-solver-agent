import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../api/client";
import { ApiError } from "../api/client";
import { makeDetail, makeSummary } from "../test/fixtures";
import { RUN_REFRESH_MS, useRun } from "./useRun";
import { BUSY_REFRESH_MS, IDLE_REFRESH_MS, useRuns } from "./useRuns";

const listRuns = vi.spyOn(client, "listRuns");
const getRun = vi.spyOn(client, "getRun");

function setHidden(hidden: boolean) {
  Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
}

beforeEach(() => {
  vi.useFakeTimers();
  listRuns.mockReset();
  getRun.mockReset();
  setHidden(false);
});

afterEach(() => {
  vi.useRealTimers();
  setHidden(false);
});

const flush = () => act(() => vi.advanceTimersByTimeAsync(0));
const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

describe("useRuns", () => {
  it("loads the runs straight away", async () => {
    listRuns.mockResolvedValue({ items: [makeSummary({ status: "completed" })], total: 1 });
    const { result } = renderHook(() => useRuns());
    expect(result.current.loading).toBe(true);
    await flush();
    expect(result.current.loading).toBe(false);
    expect(result.current.runs).toHaveLength(1);
    expect(result.current.total).toBe(1);
    expect(result.current.error).toBeNull();
  });

  it("refreshes quickly while a run is working", async () => {
    listRuns.mockResolvedValue({ items: [makeSummary({ status: "running" })], total: 1 });
    renderHook(() => useRuns());
    await flush();
    expect(listRuns).toHaveBeenCalledTimes(1);
    await advance(BUSY_REFRESH_MS - 1);
    expect(listRuns).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(listRuns).toHaveBeenCalledTimes(2);
  });

  it("treats a queued run as working too", async () => {
    listRuns.mockResolvedValue({ items: [makeSummary({ status: "queued" })], total: 1 });
    renderHook(() => useRuns());
    await flush();
    await advance(BUSY_REFRESH_MS);
    expect(listRuns).toHaveBeenCalledTimes(2);
  });

  it("slows down when nothing is working, including a run waiting for approval", async () => {
    listRuns.mockResolvedValue({ items: [makeSummary({ status: "awaiting_approval" })], total: 1 });
    renderHook(() => useRuns());
    await flush();
    await advance(BUSY_REFRESH_MS);
    expect(listRuns).toHaveBeenCalledTimes(1);
    await advance(IDLE_REFRESH_MS - BUSY_REFRESH_MS);
    expect(listRuns).toHaveBeenCalledTimes(2);
  });

  it("keeps the last runs when a refresh fails and recovers on the next one", async () => {
    listRuns
      .mockResolvedValueOnce({ items: [makeSummary({ status: "running" })], total: 1 })
      .mockRejectedValueOnce(new ApiError("network", "offline"))
      .mockResolvedValue({ items: [makeSummary({ status: "completed" })], total: 1 });
    const { result } = renderHook(() => useRuns());
    await flush();
    await advance(BUSY_REFRESH_MS);
    expect(result.current.error?.message).toBe("offline");
    expect(result.current.runs).toHaveLength(1);
    await advance(IDLE_REFRESH_MS);
    expect(result.current.error).toBeNull();
    expect(result.current.runs[0]?.status).toBe("completed");
  });

  it("reports an error on the very first load", async () => {
    listRuns.mockRejectedValue(new ApiError("network", "offline"));
    const { result } = renderHook(() => useRuns());
    await flush();
    expect(result.current.loading).toBe(false);
    expect(result.current.error?.kind).toBe("network");
    expect(result.current.runs).toEqual([]);
  });

  it("does not call the server while the tab is hidden, and catches up afterwards", async () => {
    listRuns.mockResolvedValue({ items: [], total: 0 });
    setHidden(true);
    renderHook(() => useRuns());
    await flush();
    await advance(IDLE_REFRESH_MS * 2);
    expect(listRuns).not.toHaveBeenCalled();
    setHidden(false);
    await advance(IDLE_REFRESH_MS);
    expect(listRuns).toHaveBeenCalledTimes(1);
  });

  it("refreshes at once when asked", async () => {
    listRuns.mockResolvedValue({ items: [], total: 0 });
    const { result } = renderHook(() => useRuns());
    await flush();
    act(() => result.current.refresh());
    await flush();
    expect(listRuns).toHaveBeenCalledTimes(2);
  });

  it("stops polling and cancels the request when the page goes away", async () => {
    listRuns.mockResolvedValue({ items: [makeSummary({ status: "running" })], total: 1 });
    const { unmount } = renderHook(() => useRuns());
    await flush();
    const signal = listRuns.mock.calls[0]?.[0]?.signal;
    unmount();
    expect(signal?.aborted).toBe(true);
    await advance(IDLE_REFRESH_MS * 3);
    expect(listRuns).toHaveBeenCalledTimes(1);
  });
});

describe("useRun", () => {
  it("loads one run and keeps checking while it is not final", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "running" }));
    const { result } = renderHook(() => useRun("r1"));
    expect(result.current.loading).toBe(true);
    await flush();
    expect(result.current.run?.status).toBe("running");
    await advance(RUN_REFRESH_MS);
    expect(getRun).toHaveBeenCalledTimes(2);
  });

  it("keeps checking a run that waits for approval (the user may decide elsewhere)", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "awaiting_approval" }));
    renderHook(() => useRun("r1"));
    await flush();
    await advance(RUN_REFRESH_MS);
    expect(getRun).toHaveBeenCalledTimes(2);
  });

  it.each(["completed", "failed", "rejected", "cancelled"])("stops checking once the run is %s", async (status) => {
    getRun.mockResolvedValue(makeDetail({ status }));
    renderHook(() => useRun("r1"));
    await flush();
    await advance(RUN_REFRESH_MS * 5);
    expect(getRun).toHaveBeenCalledTimes(1);
  });

  it("stops checking a run that does not exist, but keeps trying after a network error", async () => {
    getRun.mockRejectedValue(new ApiError("not_found", "Run not found: r1", 404));
    const missing = renderHook(() => useRun("r1"));
    await flush();
    expect(missing.result.current.error?.kind).toBe("not_found");
    await advance(RUN_REFRESH_MS * 3);
    expect(getRun).toHaveBeenCalledTimes(1);

    getRun.mockReset();
    getRun.mockRejectedValueOnce(new ApiError("network", "offline")).mockResolvedValue(makeDetail({ status: "completed" }));
    const flaky = renderHook(() => useRun("r2"));
    await flush();
    expect(flaky.result.current.error?.kind).toBe("network");
    await advance(RUN_REFRESH_MS);
    expect(flaky.result.current.error).toBeNull();
    expect(flaky.result.current.run?.status).toBe("completed");
  });

  it("starts from 'loading' when it is pointed at another run", async () => {
    getRun.mockImplementation((id) => Promise.resolve(makeDetail({ run_id: id, status: "completed" })));
    const { result, rerender } = renderHook(({ id }) => useRun(id), { initialProps: { id: "a" } });
    await flush();
    expect(result.current.run?.run_id).toBe("a");
    getRun.mockImplementation(() => new Promise(() => {}));
    rerender({ id: "b" });
    expect(result.current.run).toBeNull();
    expect(result.current.loading).toBe(true);
  });

  it("does not call the server while the tab is hidden", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "running" }));
    setHidden(true);
    renderHook(() => useRun("r1"));
    await flush();
    await advance(RUN_REFRESH_MS * 3);
    expect(getRun).not.toHaveBeenCalled();
  });

  it("stops when the page goes away", async () => {
    getRun.mockResolvedValue(makeDetail({ status: "running" }));
    const { unmount } = renderHook(() => useRun("r1"));
    await flush();
    unmount();
    await advance(RUN_REFRESH_MS * 3);
    expect(getRun).toHaveBeenCalledTimes(1);
  });
});
