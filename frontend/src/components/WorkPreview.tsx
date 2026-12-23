import {
  SandpackCodeViewer,
  SandpackPreview,
  SandpackProvider,
  useSandpack,
} from "@codesandbox/sandpack-react";
import { useEffect, useRef, useState } from "react";
import type { RuntimeErrorItem } from "../lib/api";
import { SANDBOX_DEPENDENCIES, SANDBOX_EXTERNAL_RESOURCES, toRuntimeError } from "../lib/sandbox";

export type Tab = "preview" | "code" | "versions";

/**
 * PreviewRuntime contract: everything the app needs from "something that can run a generated
 * project". Pages depend only on this, so the in-browser Sandpack implementation below can be
 * swapped for a remote sandbox (e.g. a container/E2B that serves the project over a URL) without
 * touching the workspace or the public page.
 */
export interface PreviewRuntimeProps {
  /** Changes whenever the project content changes; implementations restart on a new key. */
  versionKey: string;
  files: Record<string, string>;
  tab: Tab;
  /** Compile/runtime errors from the running app. Only the current version passes this. */
  onRuntimeErrors?: (errors: RuntimeErrorItem[]) => void;
  /**
   * Optional same-origin URL of a server-built copy of the app. When the primary runtime cannot load
   * (e.g. codesandbox.io blocked) the component falls back to showing it in a sandboxed iframe.
   */
  previewUrl?: string;
}

/**
 * Sandpack implementation of PreviewRuntime. One SandpackProvider hosts both the preview and
 * the code viewer; the tabs only toggle visibility, so switching tabs never restarts the bundler.
 */
export function WorkPreview({ versionKey, files, tab, onRuntimeErrors, previewUrl }: PreviewRuntimeProps) {
  const paths = Object.keys(files).sort((a, b) => (a === "/App.tsx" ? -1 : b === "/App.tsx" ? 1 : a.localeCompare(b)));
  const [fallback, setFallback] = useState(false);
  const [autoSwitch, setAutoSwitch] = useState(true);
  useEffect(() => {
    // A new version always tries the primary runtime first.
    setFallback(false);
    setAutoSwitch(true);
  }, [versionKey]);

  return (
    <SandpackProvider
      key={versionKey}
      template="react-ts"
      files={files}
      customSetup={{ dependencies: SANDBOX_DEPENDENCIES }}
      options={{
        externalResources: SANDBOX_EXTERNAL_RESOURCES,
        activeFile: "/App.tsx",
        visibleFiles: paths,
        recompileMode: "delayed",
        recompileDelay: 300,
        // Sandpack gives up after 40s by default; slow networks / cold CDN builds need longer.
        bundlerTimeOut: 90000,
      }}
      style={{ height: "100%" }}
    >
      <ErrorReporter onErrors={onRuntimeErrors} />
      <div className={tab === "preview" ? "relative h-full" : "hidden"}>
        {fallback && previewUrl ? (
          <ServerPreview
            url={previewUrl}
            onErrors={onRuntimeErrors}
            onBack={() => {
              setAutoSwitch(false);
              setFallback(false);
            }}
          />
        ) : (
          <>
            <LoadWatcher
              enabled={!!previewUrl}
              autoSwitch={autoSwitch}
              onSwitch={() => setFallback(true)}
            />
            <TimeoutHint />
            <SandpackPreview
              showNavigator={false}
              showOpenInCodeSandbox={false}
              showRefreshButton
              style={{ height: "100%" }}
            />
          </>
        )}
      </div>
      <div className={tab === "code" ? "h-full" : "hidden"}>
        <CodeBrowser paths={paths} />
      </div>
    </SandpackProvider>
  );
}

const SLOW_AFTER_MS = 10_000; // offer the backup preview
const AUTO_SWITCH_AFTER_MS = 25_000; // and use it automatically

/** Watches the primary runtime; if it has not finished loading, offers / performs the fallback. */
function LoadWatcher({
  enabled,
  autoSwitch,
  onSwitch,
}: {
  enabled: boolean;
  autoSwitch: boolean;
  onSwitch: () => void;
}) {
  const { sandpack, listen } = useSandpack();
  const [loaded, setLoaded] = useState(false);
  const [slow, setSlow] = useState(false);
  const switchRef = useRef(onSwitch);
  switchRef.current = onSwitch;

  useEffect(() => listen((msg) => msg.type === "done" && setLoaded(true)), [listen]);

  useEffect(() => {
    if (!enabled || loaded) return;
    const slowTimer = setTimeout(() => setSlow(true), SLOW_AFTER_MS);
    const autoTimer = autoSwitch ? setTimeout(() => switchRef.current(), AUTO_SWITCH_AFTER_MS) : undefined;
    return () => {
      clearTimeout(slowTimer);
      clearTimeout(autoTimer);
    };
  }, [enabled, loaded, autoSwitch]);

  useEffect(() => {
    if (enabled && autoSwitch && sandpack.status === "timeout") switchRef.current();
  }, [enabled, autoSwitch, sandpack.status]);

  if (!enabled || loaded || !slow) return null;
  return (
    <div className="absolute inset-x-3 top-3 z-20 flex items-center justify-between gap-3 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-2 text-xs text-indigo-900 shadow">
      <span>预览加载比较慢，可能是网络或浏览器扩展拦截了在线预览服务。</span>
      <button
        onClick={() => switchRef.current()}
        className="shrink-0 rounded-md bg-indigo-600 px-2 py-1 font-medium text-white hover:bg-indigo-700"
      >
        使用备用预览
      </button>
    </div>
  );
}

/**
 * The same app, built on OUR server (no external CDN). It is generated code, so it runs in a sandboxed
 * iframe WITHOUT allow-same-origin: a unique origin, no cookies, no access to our API. Runtime errors
 * come back via postMessage and feed the same auto-fix flow as the Sandpack preview.
 */
function ServerPreview({
  url,
  onErrors,
  onBack,
}: {
  url: string;
  onErrors?: (errors: RuntimeErrorItem[]) => void;
  onBack: () => void;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const cb = useRef(onErrors);
  cb.current = onErrors;

  useEffect(() => {
    let buffer: RuntimeErrorItem[] = [];
    let timer: ReturnType<typeof setTimeout> | undefined;
    const onMessage = (e: MessageEvent) => {
      const d = e.data;
      if (e.source !== frame.current?.contentWindow || !d || d.source !== "mini-atoms-preview" || d.type !== "error") return;
      // Line numbers point into the minified bundle, so only the message is useful.
      const message = String(d.message ?? "Error").slice(0, 1800);
      if (!buffer.some((x) => x.message === message)) buffer.push({ message });
      clearTimeout(timer);
      timer = setTimeout(() => {
        const batch = buffer.splice(0, 5);
        buffer = [];
        if (batch.length) cb.current?.(batch);
      }, 1500);
    };
    window.addEventListener("message", onMessage);
    return () => {
      window.removeEventListener("message", onMessage);
      clearTimeout(timer);
    };
  }, [url]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 items-center justify-between gap-3 border-b border-indigo-100 bg-indigo-50 px-3 py-1.5 text-xs text-indigo-900">
        <span>备用预览（由服务器构建，不依赖外部网络）· 刷新页面后数据不会保留</span>
        <button onClick={onBack} className="shrink-0 font-medium underline">
          切回在线预览
        </button>
      </div>
      <iframe
        ref={frame}
        key={url}
        src={url}
        title="server preview"
        sandbox="allow-scripts allow-forms allow-modals allow-popups"
        className="min-h-0 w-full flex-1 border-0 bg-white"
      />
    </div>
  );
}

/**
 * Sandpack fetches its bundler and the npm packages from codesandbox.io. When that is blocked
 * (ad-blockers, privacy extensions, proxies) it only says "Couldn't connect to server", which
 * looks like OUR app is broken. Explain what is going on and what the user can do.
 */
function TimeoutHint() {
  const { sandpack } = useSandpack();
  if (sandpack.status !== "timeout") return null;
  return (
    <div className="absolute inset-x-3 bottom-3 z-10 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900 shadow">
      <p className="font-medium">预览加载超时（不是生成失败，代码已经保存）</p>
      <p className="mt-1">
        预览需要从 codesandbox.io 下载运行环境，可能被网络、代理或浏览器扩展（广告拦截、隐私保护）拦住了。
        「Try again」只有在拦截解除之后才有用（不用刷新页面），否则会再等一轮后重新超时。建议：先用无痕窗口打开试试；
        或关掉拦截类扩展 / 换一个浏览器。也可以先去「代码」页查看，或点右上角「下载」在本地运行。
      </p>
    </div>
  );
}

function CodeBrowser({ paths }: { paths: string[] }) {
  const { sandpack } = useSandpack();
  return (
    <div className="flex h-full min-h-0 flex-col md:flex-row">
      <ul className="shrink-0 overflow-auto border-b border-slate-200 bg-slate-50 p-2 text-xs md:w-52 md:border-b-0 md:border-r">
        {paths.map((p) => (
          <li key={p}>
            <button
              onClick={() => sandpack.setActiveFile(p)}
              className={
                "w-full truncate rounded px-2 py-1.5 text-left font-mono " +
                (sandpack.activeFile === p ? "bg-indigo-100 text-indigo-700" : "text-slate-600 hover:bg-slate-100")
              }
            >
              {p}
            </button>
          </li>
        ))}
      </ul>
      <div className="min-h-0 flex-1 overflow-auto">
        <SandpackCodeViewer showTabs={false} showLineNumbers />
      </div>
    </div>
  );
}

/** Collects compile/runtime errors from the sandbox and reports each burst once (debounced). */
function ErrorReporter({ onErrors }: { onErrors?: (errors: RuntimeErrorItem[]) => void }) {
  const { listen } = useSandpack();
  const buffer = useRef<RuntimeErrorItem[]>([]);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const cb = useRef(onErrors);
  cb.current = onErrors;

  useEffect(() => {
    const unsubscribe = listen((msg) => {
      if (msg.type !== "action" || (msg as { action?: string }).action !== "show-error") return;
      const err = toRuntimeError(msg as never);
      if (!buffer.current.some((e) => e.message === err.message)) buffer.current.push(err);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => {
        const batch = buffer.current.splice(0, 5);
        buffer.current = [];
        if (batch.length) cb.current?.(batch);
      }, 1500);
    });
    // `listen` changes identity as sandbox state updates, so re-subscribing must NOT cancel a
    // pending debounced report; the timer is only cleared on unmount (below).
    return unsubscribe;
  }, [listen]);

  useEffect(() => () => clearTimeout(timer.current), []);

  return null;
}
