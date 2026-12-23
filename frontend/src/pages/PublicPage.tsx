import { Code2, Eye, Loader2, Sparkles, TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { WorkPreview, type Tab } from "../components/WorkPreview";
import { ApiError, api, type PublicApp } from "../lib/api";

export default function PublicPage() {
  const { slug = "" } = useParams();
  const [app, setApp] = useState<PublicApp | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("preview");

  useEffect(() => {
    api
      .getPublic(slug)
      .then((a) => {
        setApp(a);
        document.title = `${a.title} · Mini Atoms`;
      })
      .catch((e) => setError(e instanceof ApiError && e.status === 404 ? "页面不存在或已取消发布" : "加载失败，请稍后重试"));
  }, [slug]);

  if (error)
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 text-slate-600">
        <TriangleAlert className="text-amber-500" />
        <p>{error}</p>
        <Link to="/" className="text-indigo-600 hover:underline">用 Mini Atoms 做一个自己的</Link>
      </div>
    );
  if (!app)
    return (
      <div className="flex min-h-screen items-center justify-center text-slate-400">
        <Loader2 className="animate-spin" />
      </div>
    );

  return (
    <div className="flex h-screen flex-col">
      <header className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-slate-200 bg-white px-4">
        <div className="flex min-w-0 items-center gap-3">
          <h1 className="truncate font-semibold text-slate-800">{app.title}</h1>
          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-500">只读 · v{app.version_number}</span>
          <nav className="ml-2 flex gap-1">
            {(
              [
                ["preview", "预览", Eye],
                ["code", "代码", Code2],
              ] as const
            ).map(([id, label, Icon]) => (
              <button
                key={id}
                onClick={() => setTab(id)}
                className={"flex items-center gap-1 rounded-md px-2.5 py-1 text-sm " + (tab === id ? "bg-indigo-50 font-medium text-indigo-700" : "text-slate-500 hover:bg-slate-100")}
              >
                <Icon size={14} /> {label}
              </button>
            ))}
          </nav>
        </div>
        <Link to="/" className="flex shrink-0 items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700">
          <Sparkles size={14} /> 做一个自己的
        </Link>
      </header>
      <main className="min-h-0 flex-1">
        <WorkPreview
          versionKey={`${app.slug}-${app.version_number}`}
          files={app.files}
          tab={tab}
          previewUrl={`/api/p/${encodeURIComponent(app.slug)}/preview`}
        />
      </main>
    </div>
  );
}
