import {
  SandpackCodeViewer,
  SandpackPreview,
  SandpackProvider,
  useSandpack,
} from "@codesandbox/sandpack-react";
import { useEffect, useRef } from "react";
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
}

/**
 * Sandpack implementation of PreviewRuntime. One SandpackProvider hosts both the preview and
 * the code viewer; the tabs only toggle visibility, so switching tabs never restarts the bundler.
 */
export function WorkPreview({ versionKey, files, tab, onRuntimeErrors }: PreviewRuntimeProps) {
  const paths = Object.keys(files).sort((a, b) => (a === "/App.tsx" ? -1 : b === "/App.tsx" ? 1 : a.localeCompare(b)));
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
      }}
      style={{ height: "100%" }}
    >
      <ErrorReporter onErrors={onRuntimeErrors} />
      <div className={tab === "preview" ? "h-full" : "hidden"}>
        <SandpackPreview
          showNavigator={false}
          showOpenInCodeSandbox={false}
          showRefreshButton
          style={{ height: "100%" }}
        />
      </div>
      <div className={tab === "code" ? "h-full" : "hidden"}>
        <CodeBrowser paths={paths} />
      </div>
    </SandpackProvider>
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
