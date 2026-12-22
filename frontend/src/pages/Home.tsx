import { ArrowUp, Loader2, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, type ProjectSummary } from "../lib/api";

const EXAMPLES = [
  { title: "番茄钟", prompt: "做一个番茄钟应用：25 分钟专注 / 5 分钟休息，可以添加任务并记录每天完成的番茄数，带统计图表" },
  { title: "记账本", prompt: "做一个个人记账应用：记录收支、按分类统计，用饼图展示本月支出，支持按月份筛选" },
  { title: "习惯打卡", prompt: "做一个习惯打卡应用：可以添加多个习惯，每天打卡，显示连续打卡天数和最近 30 天的热力图" },
  { title: "看板", prompt: "做一个 Kanban 看板：待办 / 进行中 / 已完成三列，可以新增、编辑、删除卡片，并在列之间切换状态" },
];

export default function Home() {
  const nav = useNavigate();
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [recent, setRecent] = useState<ProjectSummary[]>([]);

  useEffect(() => {
    api.listProjects().then(setRecent).catch(() => {});
  }, []);

  const submit = async (text = prompt) => {
    const t = text.trim();
    if (!t || busy) return;
    setBusy(true);
    setError(null);
    try {
      const { project } = await api.createProject(t);
      nav(`/projects/${project.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "创建失败，请重试");
      setBusy(false);
    }
  };

  return (
    <main className="mx-auto flex min-h-screen max-w-3xl flex-col px-4 pb-16 pt-20">
      <div className="text-center">
        <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-indigo-600 text-white">
          <Sparkles />
        </div>
        <h1 className="text-4xl font-bold tracking-tight text-slate-900">想做个什么应用？</h1>
        <p className="mt-2 text-slate-500">描述你的想法，AI 智能体会规划、编写并实时预览一个 React 应用</p>
      </div>

      <div className="mt-8 rounded-2xl border border-slate-200 bg-white p-3 shadow-sm focus-within:border-indigo-400 focus-within:ring-4 focus-within:ring-indigo-100">
        <textarea
          autoFocus
          rows={4}
          maxLength={4000}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
              e.preventDefault();
              submit();
            }
          }}
          placeholder="例如：做一个带分类统计的记账应用……"
          className="w-full resize-none bg-transparent px-2 py-1 text-base outline-none"
        />
        <div className="flex items-center justify-between px-1">
          <span className="text-xs text-slate-400">⌘/Ctrl + Enter 发送</span>
          <button
            onClick={() => submit()}
            disabled={!prompt.trim() || busy}
            className="flex items-center gap-1.5 rounded-xl bg-indigo-600 px-4 py-2 text-sm font-medium text-white transition hover:bg-indigo-700 disabled:cursor-not-allowed disabled:bg-slate-300"
          >
            {busy ? <Loader2 size={16} className="animate-spin" /> : <ArrowUp size={16} />}
            开始生成
          </button>
        </div>
      </div>
      {error && <p className="mt-2 text-sm text-red-600">{error}</p>}

      <section className="mt-6">
        <h2 className="mb-2 text-sm font-medium text-slate-500">试试这些</h2>
        <div className="grid gap-2 sm:grid-cols-2">
          {EXAMPLES.map((ex) => (
            <button
              key={ex.title}
              disabled={busy}
              onClick={() => setPrompt(ex.prompt)}
              onDoubleClick={() => submit(ex.prompt)}
              className="rounded-xl border border-slate-200 bg-white p-3 text-left transition hover:border-indigo-300 hover:shadow-sm disabled:opacity-50"
            >
              <div className="font-medium text-slate-800">{ex.title}</div>
              <div className="mt-0.5 line-clamp-2 text-xs text-slate-500">{ex.prompt}</div>
            </button>
          ))}
        </div>
        <p className="mt-1.5 text-xs text-slate-400">单击填入输入框，双击直接生成</p>
      </section>

      {recent.length > 0 && (
        <section className="mt-10">
          <h2 className="mb-2 text-sm font-medium text-slate-500">最近的项目</h2>
          <ul className="divide-y divide-slate-100 rounded-xl border border-slate-200 bg-white">
            {recent.slice(0, 8).map((p) => (
              <li key={p.id}>
                <Link to={`/projects/${p.id}`} className="flex items-center justify-between px-4 py-3 hover:bg-slate-50">
                  <span className="truncate font-medium text-slate-700">{p.title}</span>
                  <span className="ml-3 shrink-0 text-xs text-slate-400">{new Date(p.updated_at).toLocaleString()}</span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </main>
  );
}
