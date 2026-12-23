import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FileCode2,
  FileMinus,
  Loader2,
  RefreshCw,
  Save,
  Sparkles,
  XCircle,
} from "lucide-react";
import { useMemo, useState } from "react";
import { useRunEvents, type RunEvent } from "../lib/events";
import { buildTimeline, type TimelineItem } from "../lib/timeline";

interface Props {
  runId: string;
  kind: "create" | "iterate" | "fix";
  /** Live runs are always expanded; collapsed runs only load their events when opened. */
  live: boolean;
  /** The latest run starts expanded so a refreshed page shows what the agent just did. */
  defaultOpen?: boolean;
  onTerminal?: (e: RunEvent) => void;
}

const KIND_LABEL = { create: "生成应用", iterate: "修改应用", fix: "自动修复" } as const;

export function RunTimeline({ runId, kind, live, defaultOpen = false, onTerminal }: Props) {
  const [open, setOpen] = useState(live || defaultOpen);
  const expanded = live || open;
  return (
    <div className="rounded-xl border border-slate-200 bg-white text-sm shadow-sm">
      <button
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-slate-600"
        onClick={() => setOpen(!open)}
        disabled={live}
      >
        {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        <span className="font-medium">{KIND_LABEL[kind]}</span>
        <span className="text-xs text-slate-400">执行步骤</span>
      </button>
      {expanded && <TimelineBody runId={runId} onTerminal={onTerminal} />}
    </div>
  );
}

function TimelineBody({ runId, onTerminal }: { runId: string; onTerminal?: (e: RunEvent) => void }) {
  const { events, connected } = useRunEvents(runId, onTerminal);
  const { items, finished } = useMemo(() => buildTimeline(events), [events]);

  return (
    <ol className="space-y-2 border-t border-slate-100 px-3 py-3">
      {items.length === 0 && (
        <li className="flex items-center gap-2 text-slate-400">
          <Loader2 size={14} className="animate-spin" /> 排队中…
        </li>
      )}
      {items.map((it) => (
        <li key={it.key}>
          <Item item={it} />
        </li>
      ))}
      {!finished && !connected && items.length > 0 && (
        <li className="text-xs text-amber-600">连接中断，正在重连…</li>
      )}
    </ol>
  );
}

function Item({ item }: { item: TimelineItem }) {
  switch (item.kind) {
    case "step":
      return (
        <div className="flex items-center gap-2 font-medium text-slate-700">
          {item.status === "active" ? (
            <Loader2 size={14} className="animate-spin text-indigo-500" />
          ) : (
            <CheckCircle2 size={14} className="text-emerald-500" />
          )}
          {item.label}
        </div>
      );
    case "planner":
      return (
        <div className="ml-5 rounded-lg border border-indigo-100 bg-indigo-50/60 p-3">
          <div className="flex items-center gap-1.5 font-semibold text-indigo-700">
            <Sparkles size={14} /> {item.spec.title}
          </div>
          {item.spec.summary && <p className="mt-1 text-slate-600">{item.spec.summary}</p>}
          {item.spec.features?.length > 0 && (
            <ul className="mt-2 flex flex-wrap gap-1.5">
              {item.spec.features.map((f: string) => (
                <li key={f} className="rounded-full bg-white px-2 py-0.5 text-xs text-slate-600 ring-1 ring-indigo-100">
                  {f}
                </li>
              ))}
            </ul>
          )}
          {item.degraded && (
            <p className="mt-2 text-xs text-amber-600">
              {item.reason ? "模型暂时不可用，已跳过需求规划，直接按你的描述生成" : "需求解析不完整，已直接使用原始描述"}
            </p>
          )}
        </div>
      );
    case "file":
      return <FileRow item={item} />;
    case "check":
      return item.ok ? (
        <div className="ml-5 flex items-center gap-1.5 text-emerald-600">
          <CheckCircle2 size={14} /> 检查通过
        </div>
      ) : (
        <div className="ml-5 rounded-lg border border-amber-200 bg-amber-50 p-2 text-amber-800">
          <div className="flex items-center gap-1.5 font-medium">
            <AlertTriangle size={14} /> 检查未通过
          </div>
          <IssueList issues={item.issues} />
        </div>
      );
    case "retry":
      return (
        <div className="ml-5 flex items-center gap-1.5 text-amber-600">
          <RefreshCw size={14} /> 已把问题反馈给工程师，自动重试一次
        </div>
      );
    case "saved":
      return (
        <div className="flex items-center gap-2 font-medium text-emerald-700">
          <Save size={14} /> 已保存为 v{item.number}
        </div>
      );
    case "error":
      return (
        <div className="rounded-lg border border-red-200 bg-red-50 p-2 text-red-700">
          <div className="flex items-center gap-1.5 font-medium">
            <XCircle size={14} /> 运行失败
          </div>
          <p className="mt-1 break-words text-xs">{item.message}</p>
        </div>
      );
  }
}

function FileRow({ item }: { item: Extract<TimelineItem, { kind: "file" }> }) {
  const base = "ml-5 flex items-center gap-1.5 font-mono text-xs";
  if (item.status === "writing")
    return (
      <div className={`${base} text-indigo-600`}>
        <Loader2 size={12} className="animate-spin" /> 正在写入 {item.path}
      </div>
    );
  if (item.status === "deleted")
    return (
      <div className={`${base} text-slate-500`}>
        <FileMinus size={12} /> 删除 {item.path}
      </div>
    );
  if (item.status === "rejected")
    return (
      <div className={`${base} text-amber-600`}>
        <AlertTriangle size={12} /> {item.path} 被拒绝{item.reason ? `（${item.reason}）` : ""}
      </div>
    );
  return (
    <div className={`${base} text-slate-600`}>
      <FileCode2 size={12} className="text-emerald-500" /> {item.action === "update" ? "更新" : "创建"} {item.path}
      {item.bytes !== undefined && <span className="text-slate-400">· {(item.bytes / 1024).toFixed(1)} KB</span>}
    </div>
  );
}

function IssueList({ issues }: { issues: string[] }) {
  return (
    <ul className="mt-1 list-disc space-y-0.5 pl-5 text-xs">
      {issues.map((i) => (
        <li key={i}>{i}</li>
      ))}
    </ul>
  );
}
