import { useCallback, useEffect, useRef, useState } from "react";
import { apiGet } from "../api/client";

export interface TaskStatus {
  celery_task_id?: string;
  task_id?: string;
  status: "pending" | "running" | "done" | "failed" | string;
  progress?: Array<Record<string, unknown>>;
  result: Record<string, unknown> | null;
  error?: string | null;
  message?: string;
}

const DONE_STATUSES = new Set(["done", "success"]);
const FAILED_STATUSES = new Set(["failed", "failure", "error", "broker_unavailable"]);

interface UseTaskPollingOptions {
  intervalMs?: number;
  maxAttempts?: number;
  endpoint?: string;  // e.g. "/video/status", "/system/media/status"
  onUpdate?: (status: TaskStatus) => void;
  onDone?: (result: Record<string, unknown>) => void;
  onError?: (error: string) => void;
}

export function useTaskPolling(options: UseTaskPollingOptions = {}) {
  const { intervalMs = 2000, maxAttempts = 150, endpoint = "/resources/tasks" } = options;
  const onUpdateRef = useRef(options.onUpdate);
  const onDoneRef = useRef(options.onDone);
  const onErrorRef = useRef(options.onError);
  onUpdateRef.current = options.onUpdate;
  onDoneRef.current = options.onDone;
  onErrorRef.current = options.onError;

  const [taskStatus, setTaskStatus] = useState<TaskStatus | null>(null);
  const [polling, setPolling] = useState(false);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const attemptsRef = useRef(0);
  const inFlightRef = useRef(false);

  const stopPolling = useCallback(() => {
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    setPolling(false);
  }, []);

  const startPolling = useCallback((taskId: string) => {
    stopPolling();
    setPolling(true);
    attemptsRef.current = 0;
    inFlightRef.current = false;

    const poll = async () => {
      if (inFlightRef.current) return;
      inFlightRef.current = true;
      attemptsRef.current += 1;
      try {
        const status = await apiGet<TaskStatus>(`${endpoint}/${taskId}`);
        setTaskStatus(status);
        onUpdateRef.current?.(status);

        if (DONE_STATUSES.has(status.status)) {
          stopPolling();
          onDoneRef.current?.(status.result ?? {});
          return;
        }
        if (FAILED_STATUSES.has(status.status)) {
          stopPolling();
          const errMsg = status.error ?? (status.result as Record<string, unknown>)?.message as string ?? status.message ?? "任务失败";
          onErrorRef.current?.(errMsg);
          return;
        }
        if (attemptsRef.current >= maxAttempts) {
          stopPolling();
          onErrorRef.current?.("任务超时");
        }
      } catch (e) {
        if (attemptsRef.current >= maxAttempts) {
          stopPolling();
          onErrorRef.current?.(e instanceof Error ? e.message : "轮询失败");
        }
      } finally {
        inFlightRef.current = false;
      }
    };

    poll();
    timerRef.current = setInterval(poll, intervalMs);
  }, [intervalMs, maxAttempts, stopPolling]);

  useEffect(() => {
    return () => {
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
    };
  }, []);

  return { taskStatus, polling, startPolling, stopPolling };
}
