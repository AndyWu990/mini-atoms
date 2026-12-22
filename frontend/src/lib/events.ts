import { useEffect, useRef, useState } from "react";

export interface RunEvent {
  seq: number;
  type: string;
  data: Record<string, any>;
}

const EVENT_TYPES = [
  "run.started",
  "step.started",
  "planner.result",
  "file.writing",
  "file.written",
  "file.deleted",
  "file.rejected",
  "checker.result",
  "checker.retry",
  "version.saved",
  "run.completed",
  "run.failed",
];

export const isTerminal = (type: string) => type === "run.completed" || type === "run.failed";

/**
 * Subscribes to a run's SSE stream. The server replays stored events first, so a page refresh
 * rebuilds the whole timeline. On reconnect we pass `after=<last seq>` explicitly instead of
 * relying on EventSource's automatic reconnect, which keeps replays duplicate-free.
 */
export function useRunEvents(runId: string | null, onTerminal?: (e: RunEvent) => void) {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const terminalCb = useRef(onTerminal);
  terminalCb.current = onTerminal;

  useEffect(() => {
    setEvents([]);
    if (!runId) return;

    let es: EventSource | null = null;
    let lastSeq = 0;
    let closed = false;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;

    const connect = () => {
      es = new EventSource(`/api/runs/${runId}/events?after=${lastSeq}`);
      es.onopen = () => setConnected(true);
      for (const type of EVENT_TYPES) {
        es.addEventListener(type, (msg) => {
          const seq = Number((msg as MessageEvent).lastEventId);
          if (seq <= lastSeq) return;
          lastSeq = seq;
          const event: RunEvent = { seq, type, data: JSON.parse((msg as MessageEvent).data) };
          setEvents((prev) => [...prev, event]);
          if (isTerminal(type)) {
            closed = true;
            es?.close();
            setConnected(false);
            terminalCb.current?.(event);
          }
        });
      }
      es.onerror = () => {
        // Close and reconnect manually from the last seq we saw.
        es?.close();
        setConnected(false);
        if (!closed) retryTimer = setTimeout(connect, 1500);
      };
    };
    connect();

    return () => {
      closed = true;
      clearTimeout(retryTimer);
      es?.close();
    };
  }, [runId]);

  return { events, connected };
}
