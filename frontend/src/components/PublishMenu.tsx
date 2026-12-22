import { Check, Copy, ExternalLink, Globe, Loader2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";

interface Props {
  slug: string | null;
  publishedNumber: number | null;
  currentNumber: number | null;
  disabled: boolean;
  onPublish: () => Promise<void>;
  onUnpublish: () => Promise<void>;
}

export function PublishMenu({ slug, publishedNumber, currentNumber, disabled, onPublish, onUnpublish }: Props) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false);
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  const url = slug ? `${window.location.origin}/p/${slug}` : "";
  const outdated = slug && publishedNumber !== null && currentNumber !== null && publishedNumber !== currentNumber;

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    await navigator.clipboard.writeText(url).catch(() => {});
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="relative" ref={box}>
      <button
        onClick={() => setOpen(!open)}
        disabled={disabled}
        className={
          "flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium transition disabled:cursor-not-allowed disabled:opacity-40 " +
          (slug ? "bg-emerald-50 text-emerald-700 hover:bg-emerald-100" : "bg-indigo-600 text-white hover:bg-indigo-700")
        }
      >
        <Globe size={14} /> {slug ? "已发布" : "发布"}
      </button>

      {open && (
        <div className="absolute right-0 z-20 mt-2 w-80 rounded-xl border border-slate-200 bg-white p-4 text-sm shadow-lg">
          {!slug ? (
            <>
              <p className="text-slate-600">发布后会生成一个公开的只读链接，任何人都可以打开预览你的应用。</p>
              <button
                onClick={() => run(onPublish)}
                disabled={busy}
                className="mt-3 flex w-full items-center justify-center gap-1.5 rounded-lg bg-indigo-600 py-2 font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
              >
                {busy && <Loader2 size={14} className="animate-spin" />} 发布 v{currentNumber}
              </button>
            </>
          ) : (
            <>
              <p className="font-medium text-slate-800">公开链接（v{publishedNumber}）</p>
              <div className="mt-2 flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 p-1">
                <input readOnly value={url} onFocus={(e) => e.target.select()} className="min-w-0 flex-1 bg-transparent px-2 text-xs text-slate-600 outline-none" />
                <button onClick={copy} className="rounded-md p-1.5 text-slate-500 hover:bg-white" aria-label="复制链接">
                  {copied ? <Check size={14} className="text-emerald-600" /> : <Copy size={14} />}
                </button>
                <a href={url} target="_blank" rel="noreferrer" className="rounded-md p-1.5 text-slate-500 hover:bg-white" aria-label="打开">
                  <ExternalLink size={14} />
                </a>
              </div>
              {outdated && (
                <div className="mt-3 rounded-lg bg-amber-50 p-2 text-xs text-amber-800">
                  公开页还是 v{publishedNumber}，你已经更新到 v{currentNumber}。
                  <button onClick={() => run(onPublish)} disabled={busy} className="ml-1 font-medium underline disabled:opacity-60">
                    更新发布
                  </button>
                </div>
              )}
              <button onClick={() => run(onUnpublish)} disabled={busy} className="mt-3 text-xs text-slate-400 hover:text-red-600 disabled:opacity-60">
                取消发布
              </button>
            </>
          )}
          {error && <p className="mt-2 text-xs text-red-600">{error}</p>}
        </div>
      )}
    </div>
  );
}
