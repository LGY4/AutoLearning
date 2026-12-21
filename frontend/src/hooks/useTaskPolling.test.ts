import { describe, it, expect, vi } from "vitest";
import { renderHook, act, waitFor } from "@testing-library/react";

const { apiGetMock } = vi.hoisted(() => ({ apiGetMock: vi.fn() }));
vi.mock("../api/client", () => ({ apiGet: apiGetMock }));

import { useTaskPolling } from "./useTaskPolling";

describe("useTaskPolling", () => {
  it("treats 'success' as terminal and returns result", async () => {
    apiGetMock.mockReset();
    apiGetMock
      .mockResolvedValueOnce({ status: "running", progress: [{ stage: "a" }], result: null })
      .mockResolvedValueOnce({ status: "success", result: { resources: [1] } });
    const onDone = vi.fn();
    const onUpdate = vi.fn();
    const { result } = renderHook(() =>
      useTaskPolling({ endpoint: "/resources/tasks", intervalMs: 5, maxAttempts: 10, onDone, onUpdate })
    );
    act(() => { result.current.startPolling("t1"); });
    await waitFor(() => expect(onDone).toHaveBeenCalledWith({ resources: [1] }), { timeout: 1000 });
    expect(onUpdate).toHaveBeenCalled();
    expect(result.current.polling).toBe(false);
    expect(apiGetMock.mock.calls[0][0]).toBe("/resources/tasks/t1");
  });

  it("calls onError for failed status", async () => {
    apiGetMock.mockReset();
    apiGetMock.mockResolvedValue({ status: "failed", error: "boom", result: null });
    const onError = vi.fn();
    const { result } = renderHook(() =>
      useTaskPolling({ endpoint: "/video/status", intervalMs: 5, maxAttempts: 10, onError })
    );
    act(() => { result.current.startPolling("t2"); });
    await waitFor(() => expect(onError).toHaveBeenCalledWith("boom"), { timeout: 1000 });
    expect(result.current.polling).toBe(false);
  });

  it("times out after maxAttempts", async () => {
    apiGetMock.mockReset();
    apiGetMock.mockResolvedValue({ status: "running", result: null });
    const onError = vi.fn();
    const { result } = renderHook(() =>
      useTaskPolling({ intervalMs: 5, maxAttempts: 2, onError })
    );
    act(() => { result.current.startPolling("t3"); });
    await waitFor(() => expect(onError).toHaveBeenCalledWith("任务超时"), { timeout: 1000 });
  });
});
