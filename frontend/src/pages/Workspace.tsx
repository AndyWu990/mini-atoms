import { ArrowLeft, Code2, Download, Eye, History, Loader2, RotateCcw, TriangleAlert } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ChatPanel } from "../components/ChatPanel";
import { PublishMenu } from "../components/PublishMenu";
import { VersionList } from "../components/VersionList";
import { WorkPreview, type Tab } from "../components/WorkPreview";
import { ApiError, api, type ProjectDetail, type RuntimeErrorItem, type Version, type VersionSummary } from "../lib/api";

const TABS: { id: Tab; label: string; icon: typeof Eye }[] = [
  { id: "preview", label: "预览", icon: Eye },
  { id: "code", label: "代码", icon: Code2 },
  { id: "versions", label: "版本", icon: History },
];

export default function Workspace() {
  const { id = "" } = useParams();
  const [detail, setDetail] = useState<ProjectDetail | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("preview");
  const [viewing, setViewing] = useState<Version | null>(null);
  const [sending, setSending] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  // One automatic error report per version: the backend also caps the fix chain.
  const reported = useRef(new Set<string>());

  const reload = useCallback(async () => {
    try {
      setDetail(await api.getProject(id));
      setLoadError(null);
    } catch (e) {
      setLoadError(e instanceof ApiError && e.status === 404 ? "项目不存在，或不属于当前浏览器" : "加载失败，请刷新重试");
    }
  }, [id]);

  useEffect(() => {
    setDetail(null);
    setViewing(null);
    reload();
  }, [reload]);

  useEffect(() => {
    if (detail?.project.title) document.title = `${detail.project.title} · Mini Atoms`;
    return () => {
      document.title = "Mini Atoms";
    };
  }, [detail?.project.title]);

  const activeRun = detail?.active_run ?? null;
  const current = detail?.current_version ?? null;
  const shown = viewing ?? current;
  const lastRun = detail?.runs[detail.runs.length - 1];

  const onRunFinished = useCallback(() => {
    setViewing(null);
    reload();
  }, [reload]);

  const send = async (text: string) => {
    setSending(true);
    setActionError(null);
    try {
      await api.sendMessage(id, text);
      setViewing(null);
      await reload();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "发送失败");
    } finally {
      setSending(false);
    }
  };

  const onRuntimeErrors = useCallback(
    async (errors: RuntimeErrorItem[]) => {
      if (!current?.run_id || viewing || activeRun || reported.current.has(current.id)) return;
      reported.current.add(current.id);
      try {
        const res = await api.reportRuntimeErrors(current.run_id, errors);
        if (res.triggered) {
          setTab("preview");
          await reload();
        }
      } catch {
        /* reporting is best-effort */
      }
    },
    [current, viewing, activeRun, reload],
  );

  const view = async (v: VersionSummary) => {
    if (v.id === current?.id) return setViewing(null);
    try {
      setViewing(await api.getVersion(id, v.id));
      setTab("preview");
    } catch {
      setActionError("加载版本失败");
    }
  };

  const restore = async (v: VersionSummary) => {
    setActionError(null);
    try {
      await api.restoreVersion(id, v.id);
      setViewing(null);
      await reload();
      setTab("preview");
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "回滚失败");
    }
  };

  const failedRun = !activeRun && lastRun?.status === "failed" && lastRun.kind !== "fix" ? lastRun : null;

  const retry = async () => {
    if (!failedRun) return;
    setRetrying(true);
    setActionError(null);
    try {
      await api.retryRun(failedRun.id);
      setViewing(null);
      await reload();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "重试失败");
    } finally {
      setRetrying(false);
    }
  };

  if (loadError)
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 text-slate-600">
        <TriangleAlert className="text-amber-500" />
        <p>{loadError}</p>
        <Link to="/" className="text-indigo-600 hover:underline">返回首页</Link>
      </div>
    );
  if (!detail)
    return (
      <div className="flex min-h-screen items-center justify-center text-slate-400">
        <Loader2 className="animate-spin" />
      </div>
    );

  return (
    <div className="flex h-screen flex-col bg-slate-50">
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-slate-200 bg-white px-3">
        <Link to="/" className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100" aria-label="返回">
          <ArrowLeft size={18} />
        </Link>
        <h1 className="truncate font-semibold text-slate-800">{detail.project.title}</h1>
        {current && <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-500">v{detail.versions[0]?.number}</span>}
        <div className="ml-auto flex items-center gap-2">
          {current ? (
            <a
              href={api.exportUrl(id)}
              className="flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-sm text-slate-600 hover:bg-slate-50"
            >
              <Download size={14} /> 下载
            </a>
          ) : null}
          <PublishMenu
            slug={detail.project.published_slug}
            publishedNumber={detail.versions.find((v) => v.id === detail.project.published_version_id)?.number ?? null}
            currentNumber={detail.versions.find((v) => v.id === current?.id)?.number ?? null}
            disabled={!current}
            onPublish={async () => {
              await api.publish(id);
              await reload();
            }}
            onUnpublish={async () => {
              await api.unpublish(id);
              await reload();
            }}
          />
        </div>
      </header>

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <aside className="h-1/2 shrink-0 border-b border-slate-200 bg-slate-50 lg:h-auto lg:w-[26rem] lg:border-b-0 lg:border-r">
          <ChatPanel
            messages={detail.messages}
            runs={detail.runs}
            activeRunId={activeRun?.id ?? null}
            canSend={!activeRun && !!current}
            sending={sending}
            error={actionError}
            failedRun={failedRun}
            retrying={retrying}
            onRetry={retry}
            onSend={send}
            onRunFinished={onRunFinished}
          />
        </aside>

        <section className="flex min-h-0 flex-1 flex-col bg-white">
          <nav className="flex shrink-0 gap-1 border-b border-slate-200 px-3 pt-2">
            {TABS.map(({ id: t, label, icon: Icon }) => (
              <button
                key={t}
                onClick={() => setTab(t)}
                className={
                  "flex items-center gap-1.5 rounded-t-md border-b-2 px-3 py-2 text-sm " +
                  (tab === t ? "border-indigo-600 font-medium text-indigo-700" : "border-transparent text-slate-500 hover:text-slate-700")
                }
              >
                <Icon size={14} /> {label}
              </button>
            ))}
          </nav>

          {viewing && (
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-800">
              <span>正在查看历史版本 v{viewing.number}（只读）</span>
              <span className="flex gap-2">
                <button onClick={() => setViewing(null)} className="underline">回到当前版本</button>
                <button
                  onClick={() => restore(viewing)}
                  disabled={!!activeRun}
                  className="flex items-center gap-1 rounded bg-amber-600 px-2 py-0.5 text-white disabled:opacity-40"
                >
                  <RotateCcw size={12} /> 恢复此版本
                </button>
              </span>
            </div>
          )}

          <div className="relative min-h-0 flex-1">
            {shown && tab !== "versions" && (
              <WorkPreview
                versionKey={shown.id}
                files={shown.files}
                tab={tab}
                previewUrl={`/api/preview/${shown.id}`}
                onRuntimeErrors={viewing ? undefined : onRuntimeErrors}
              />
            )}
            {!shown && tab !== "versions" && (
              <EmptyState
                generating={!!activeRun}
                error={lastRun?.status === "failed" ? lastRun.error : null}
                retryable={!!failedRun}
                retrying={retrying}
                onRetry={retry}
              />
            )}
            {tab === "versions" && (
              <div className="h-full overflow-auto">
                <VersionList
                  versions={detail.versions}
                  currentId={current?.id ?? null}
                  viewingId={viewing?.id ?? null}
                  disabled={!!activeRun}
                  onView={view}
                  onRestore={restore}
                />
              </div>
            )}
            {activeRun && shown && tab !== "versions" && (
              <div className="pointer-events-none absolute right-3 top-3 flex items-center gap-1.5 rounded-full bg-slate-900/80 px-3 py-1 text-xs text-white">
                <Loader2 size={12} className="animate-spin" />
                {activeRun.kind === "fix" ? "正在自动修复…" : "AI 正在修改…"}
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}

function EmptyState({
  generating,
  error,
  retryable,
  retrying,
  onRetry,
}: {
  generating: boolean;
  error: string | null;
  retryable: boolean;
  retrying: boolean;
  onRetry: () => void;
}) {
  if (generating)
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 text-slate-500">
        <Loader2 className="animate-spin text-indigo-500" size={28} />
        <p>AI 正在为你构建应用，预览会在完成后出现在这里</p>
      </div>
    );
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center text-slate-500">
      <TriangleAlert className="text-amber-500" size={28} />
      <p>{error ? "生成失败" : "还没有可预览的版本"}</p>
      {error && <p className="max-w-md break-words text-xs text-slate-400">{error}</p>}
      {retryable && (
        <button
          onClick={onRetry}
          disabled={retrying}
          className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm text-white hover:bg-indigo-700 disabled:opacity-60"
        >
          {retrying ? "重试中…" : "重试"}
        </button>
      )}
    </div>
  );
}
