import type { RunEvent } from "./events";

export type TimelineItem =
  | { kind: "step"; key: string; step: string; label: string; status: "active" | "done" }
  | { kind: "planner"; key: string; spec: Record<string, any>; degraded: boolean; reason: string }
  | {
      kind: "file";
      key: string;
      path: string;
      status: "writing" | "done" | "deleted" | "rejected";
      action?: string;
      bytes?: number;
      reason?: string;
    }
  | { kind: "check"; key: string; ok: boolean; issues: string[] }
  | { kind: "retry"; key: string; issues: string[] }
  | { kind: "saved"; key: string; number: number; summary: string }
  | { kind: "error"; key: string; message: string };

/** Pure projection of the event log into UI items. Re-run on every event; it is cheap. */
export function buildTimeline(events: RunEvent[]): { items: TimelineItem[]; finished: boolean } {
  const items: TimelineItem[] = [];
  let finished = false;

  const closeActiveStep = () => {
    for (const it of items) {
      if (it.kind === "step" && it.status === "active") it.status = "done";
      // A file announced but never confirmed (rejected or truncated output) must not spin forever.
      if (it.kind === "file" && it.status === "writing") {
        it.status = "rejected";
        it.reason = "未写入";
      }
    }
  };

  for (const e of events) {
    const key = `e${e.seq}`;
    switch (e.type) {
      case "step.started":
        closeActiveStep();
        items.push({ kind: "step", key, step: e.data.step, label: e.data.label, status: "active" });
        break;
      case "planner.result":
        items.push({
          kind: "planner",
          key,
          spec: e.data.spec,
          degraded: !!e.data.degraded,
          reason: e.data.reason ?? "",
        });
        break;
      case "file.writing":
        items.push({ kind: "file", key, path: e.data.path, status: "writing" });
        break;
      case "file.written": {
        const pending = [...items]
          .reverse()
          .find((i) => i.kind === "file" && i.path === e.data.path && i.status === "writing");
        if (pending && pending.kind === "file") {
          pending.status = "done";
          pending.action = e.data.action;
          pending.bytes = e.data.bytes;
        } else {
          items.push({ kind: "file", key, path: e.data.path, status: "done", action: e.data.action, bytes: e.data.bytes });
        }
        break;
      }
      case "file.deleted":
        items.push({ kind: "file", key, path: e.data.path, status: "deleted" });
        break;
      case "file.rejected": {
        const pending = items.find((i) => i.kind === "file" && i.path === e.data.path && i.status === "writing");
        if (e.data.silent) {
          // A file the sandbox provides anyway: nothing to warn about, so drop its "writing" row.
          if (pending) items.splice(items.indexOf(pending), 1);
          break;
        }
        if (pending && pending.kind === "file") {
          pending.status = "rejected";
          pending.reason = e.data.reason;
          break;
        }
        items.push({ kind: "file", key, path: e.data.path, status: "rejected", reason: e.data.reason });
        break;
      }
      case "checker.result":
        items.push({ kind: "check", key, ok: e.data.ok, issues: e.data.issues ?? [] });
        break;
      case "checker.retry":
        items.push({ kind: "retry", key, issues: e.data.issues ?? [] });
        break;
      case "version.saved":
        items.push({ kind: "saved", key, number: e.data.number, summary: e.data.summary });
        break;
      case "run.failed":
        closeActiveStep();
        items.push({ kind: "error", key, message: e.data.error });
        finished = true;
        break;
      case "run.completed":
        closeActiveStep();
        finished = true;
        break;
    }
  }
  return { items, finished };
}
