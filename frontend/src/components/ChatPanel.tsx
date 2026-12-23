import { Bot, RotateCw, Send, Wrench } from "lucide-react";
import { Fragment, useEffect, useRef, useState } from "react";
import type { Message, Run } from "../lib/api";
import type { RunEvent } from "../lib/events";
import { RunTimeline } from "./RunTimeline";

interface Props {
  messages: Message[];
  runs: Run[];
  activeRunId: string | null;
  canSend: boolean;
  sending: boolean;
  error: string | null;
  /** The latest run failed and can be retried (never set for auto-fix runs). */
  failedRun: Run | null;
  retrying: boolean;
  onRetry: () => void;
  onSend: (text: string) => void;
  onRunFinished: (e: RunEvent) => void;
}

export function ChatPanel({
  messages,
  runs,
  activeRunId,
  canSend,
  sending,
  error,
  failedRun,
  retrying,
  onRetry,
  onSend,
  onRunFinished,
}: Props) {
  const [text, setText] = useState("");
  const bottom = useRef<HTMLDivElement>(null);
  const runById = new Map(runs.map((r) => [r.id, r]));
  const shownTimelines = new Set<string>();
  const lastRunId = runs[runs.length - 1]?.id;

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, activeRunId]);

  const submit = () => {
    const t = text.trim();
    if (!t || !canSend) return;
    onSend(t);
    setText("");
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex-1 space-y-3 overflow-y-auto p-4">
        {messages.map((m) => {
          // The first message of a run (user request, or the auto-fix notice) is followed by that run's timeline.
          const run = m.run_id ? runById.get(m.run_id) : undefined;
          const showTimeline = !!run && m.role !== "assistant" && !shownTimelines.has(run.id);
          if (showTimeline) shownTimelines.add(run!.id);
          return (
            <Fragment key={m.id}>
              <Bubble message={m} />
              {showTimeline && run && (
                <RunTimeline
                  runId={run.id}
                  kind={run.kind}
                  live={run.id === activeRunId}
                  defaultOpen={run.id === lastRunId}
                  onTerminal={run.id === activeRunId ? onRunFinished : undefined}
                />
              )}
            </Fragment>
          );
        })}
        <div ref={bottom} />
      </div>

      <div className="border-t border-slate-200 bg-white p-3">
        {failedRun && !activeRunId && (
          <div className="mb-2 flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-2 text-xs text-amber-800">
            <span className="min-w-0 flex-1 break-words">上一次运行失败：{failedRun.error ?? "未知错误"}</span>
            <button
              onClick={onRetry}
              disabled={retrying}
              className="flex shrink-0 items-center gap-1 rounded-md bg-amber-600 px-2 py-1 font-medium text-white hover:bg-amber-700 disabled:opacity-60"
            >
              <RotateCw size={12} className={retrying ? "animate-spin" : ""} /> 重试
            </button>
          </div>
        )}
        {error && <p className="mb-2 text-xs text-red-600">{error}</p>}
        <div className="flex items-end gap-2 rounded-xl border border-slate-300 bg-white p-2 focus-within:border-indigo-400 focus-within:ring-2 focus-within:ring-indigo-100">
          <textarea
            className="max-h-32 min-h-[2.5rem] flex-1 resize-none bg-transparent px-1 text-sm outline-none disabled:cursor-not-allowed"
            rows={2}
            placeholder={
              canSend
                ? "描述你想修改的地方，例如：加一个深色模式"
                : failedRun && !activeRunId
                  ? "上一次生成失败了，请先点击上方的「重试」"
                  : "正在生成，请稍候…"
            }
            value={text}
            disabled={!canSend}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                e.preventDefault();
                submit();
              }
            }}
          />
          <button
            onClick={submit}
            disabled={!canSend || !text.trim() || sending}
            className="rounded-lg bg-indigo-600 p-2 text-white transition hover:bg-indigo-700 disabled:cursor-not-allowed disabled:bg-slate-300"
            aria-label="发送"
          >
            <Send size={16} />
          </button>
        </div>
        <p className="mt-1 text-right text-[11px] text-slate-400">⌘/Ctrl + Enter 发送</p>
      </div>
    </div>
  );
}

function Bubble({ message }: { message: Message }) {
  if (message.role === "user")
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-indigo-600 px-3.5 py-2 text-sm text-white">
          {message.content}
        </div>
      </div>
    );
  if (message.role === "system")
    return (
      <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
        <Wrench size={14} className="mt-0.5 shrink-0" />
        <span className="whitespace-pre-wrap break-words">
          {systemText(message.content)}
        </span>
      </div>
    );
  return (
    <div className="flex gap-2">
      <Bot size={18} className="mt-1 shrink-0 text-indigo-500" />
      <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-tl-sm bg-slate-100 px-3.5 py-2 text-sm text-slate-800">
        {message.content}
      </div>
    </div>
  );
}

/** System messages are stored in English by the backend; localize the known ones for display. */
function systemText(content: string): string {
  if (content.startsWith("Auto-fix"))
    return "预览中检测到错误，正在自动修复：\n" + content.split("\n").slice(1).join("\n");
  const restored = content.match(/^Restored v(\d+) as v(\d+)$/);
  if (restored) return `已将 v${restored[1]} 恢复为最新版本 v${restored[2]}`;
  if (content === "Retry") return "正在重试上一次失败的运行…";
  return content;
}
