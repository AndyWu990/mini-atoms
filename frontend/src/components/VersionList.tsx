import { Eye, RotateCcw } from "lucide-react";
import type { VersionSummary } from "../lib/api";

interface Props {
  versions: VersionSummary[];
  currentId: string | null;
  viewingId: string | null;
  disabled: boolean;
  onView: (v: VersionSummary) => void;
  onRestore: (v: VersionSummary) => void;
}

export function VersionList({ versions, currentId, viewingId, disabled, onView, onRestore }: Props) {
  if (versions.length === 0) return <p className="p-6 text-sm text-slate-400">还没有版本</p>;
  return (
    <ul className="divide-y divide-slate-100 overflow-auto">
      {versions.map((v) => {
        const isCurrent = v.id === currentId;
        const isViewing = v.id === (viewingId ?? currentId);
        return (
          <li key={v.id} className={"flex items-start gap-3 px-4 py-3 " + (isViewing ? "bg-indigo-50/60" : "")}>
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <span className="font-semibold text-slate-800">v{v.number}</span>
                {isCurrent && <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[11px] text-emerald-700">当前</span>}
                <span className="text-xs text-slate-400">{new Date(v.created_at).toLocaleString()}</span>
              </div>
              <p className="mt-0.5 line-clamp-2 text-sm text-slate-600">{v.summary || "—"}</p>
            </div>
            <div className="flex shrink-0 gap-1">
              {!isViewing && (
                <button onClick={() => onView(v)} className="flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-600 hover:bg-slate-50">
                  <Eye size={12} /> 查看
                </button>
              )}
              {!isCurrent && (
                <button
                  onClick={() => onRestore(v)}
                  disabled={disabled}
                  title={disabled ? "运行期间无法回滚" : "把它恢复为最新版本"}
                  className="flex items-center gap-1 rounded-md border border-indigo-200 px-2 py-1 text-xs text-indigo-600 hover:bg-indigo-50 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <RotateCcw size={12} /> 恢复
                </button>
              )}
            </div>
          </li>
        );
      })}
    </ul>
  );
}
