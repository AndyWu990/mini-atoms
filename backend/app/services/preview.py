"""Server-side fallback preview.

The primary preview is Sandpack, which downloads its bundler and npm packages from codesandbox.io.
When that domain is blocked or slow (ad-blockers, corporate proxies, bad networks) the preview is
dead. This module builds the same project on OUR server instead, with no external requests:

  - esbuild (a static native binary, no Node needed at runtime) bundles the generated files;
  - React, recharts, lucide-react, date-fns come from a pinned node_modules shipped in the image
    (versions match frontend/src/lib/sandbox.ts);
  - Tailwind's Play script is vendored in the repo and served from our own origin.

The result is ONE self-contained HTML document, meant to be shown in a sandboxed iframe (see
api/preview.py for why that matters: the code is LLM-written and must not run with our cookies).
esbuild only bundles; it never executes the generated code.
"""

import asyncio
import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from app.agent.workspace import PathError, normalize_path

logger = logging.getLogger(__name__)

# backend/preview in the repo, /app/preview in the Docker image (app code lives in <root>/app).
DEFAULT_PREVIEW_DIR = Path(__file__).resolve().parents[2] / "preview"
MAX_BUNDLE_BYTES = 6_000_000

ENTRY_SRC = """import { createRoot } from "react-dom/client";
import App from "./App";

createRoot(document.getElementById("root")!).render(<App />);
"""

# Runs before the app, inside the sandboxed iframe.
BRIDGE_JS = r"""
(function () {
  function post(msg) {
    try { parent.postMessage(Object.assign({ source: "mini-atoms-preview" }, msg), "*"); } catch (e) {}
  }
  // In a sandbox without allow-same-origin, touching localStorage throws. Generated apps use it
  // for persistence, so give them an in-memory replacement (data lasts until the page reloads).
  function memoryStorage() {
    var d = {};
    return {
      getItem: function (k) { return Object.prototype.hasOwnProperty.call(d, k) ? d[k] : null; },
      setItem: function (k, v) { d[k] = String(v); },
      removeItem: function (k) { delete d[k]; },
      clear: function () { d = {}; },
      key: function (i) { return Object.keys(d)[i] || null; },
      get length() { return Object.keys(d).length; }
    };
  }
  ["localStorage", "sessionStorage"].forEach(function (name) {
    try { window[name].getItem("probe"); } catch (e) {
      try { Object.defineProperty(window, name, { value: memoryStorage(), configurable: true }); } catch (e2) {}
    }
  });
  window.addEventListener("error", function (e) {
    post({ type: "error", message: e.message || "Error", file: e.filename || "", line: e.lineno || 0, column: e.colno || 0 });
  });
  window.addEventListener("unhandledrejection", function (e) {
    var r = e.reason;
    post({ type: "error", message: "Unhandled rejection: " + ((r && r.message) || String(r)) });
  });
  window.addEventListener("load", function () { post({ type: "ready" }); });
})();
"""


@dataclass(frozen=True)
class PreviewResult:
    ok: bool
    errors: list[str]
    html: bytes
    html_gzip: bytes


def _escape_script(text: str) -> str:
    return text.replace("</script", "<\\/script").replace("<!--", "<\\!--")


def render_html(js: str, css: str) -> str:
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>preview</title>
<script>{BRIDGE_JS}</script>
<script src="/api/preview-assets/tailwind.js"></script>
<style>{css.replace("</style", "<\\/style")}</style>
</head><body><div id="root"></div>
<script>{_escape_script(js)}</script>
</body></html>"""


def render_error_html(errors: list[str]) -> str:
    """Shown when the build fails. Also reports the errors to the parent page (auto-fix flow)."""
    payload = json.dumps([{"type": "error", "message": f"构建失败: {e}"} for e in errors])
    shown = "\n\n".join(errors).replace("&", "&amp;").replace("<", "&lt;")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>build failed</title></head>
<body style="font-family:system-ui,sans-serif;padding:24px;color:#991b1b;background:#fef2f2">
<h3 style="margin:0 0 8px">构建失败</h3>
<pre style="white-space:pre-wrap;font-size:12px;color:#7f1d1d">{shown}</pre>
<script>
(function () {{
  var items = {_escape_script(payload)};
  items.forEach(function (m) {{
    try {{ parent.postMessage(Object.assign({{ source: "mini-atoms-preview" }}, m), "*"); }} catch (e) {{}}
  }});
}})();
</script></body></html>"""


def _result(html: str, ok: bool, errors: list[str]) -> PreviewResult:
    raw = html.encode("utf-8")
    return PreviewResult(
        ok=ok, errors=errors, html=raw, html_gzip=gzip.compress(raw, compresslevel=6)
    )


def find_esbuild(preview_dir: Path | None) -> str | None:
    """The platform-specific native binary inside node_modules (no Node.js required to run it)."""
    override = os.environ.get("ESBUILD_BIN")
    if override and Path(override).is_file():
        return override
    if preview_dir:
        for candidate in sorted((preview_dir / "node_modules" / "@esbuild").glob("*/bin/esbuild")):
            if candidate.is_file():
                return str(candidate)
    return shutil.which("esbuild")


_ERROR_SPLIT = re.compile(r"\n(?=✘ \[ERROR\])")


class PreviewBuilder:
    def __init__(
        self,
        preview_dir: Path | str | None = None,
        *,
        timeout: float = 30.0,
        concurrency: int = 2,
        cache_size: int = 32,
    ):
        self.dir = Path(preview_dir) if preview_dir else DEFAULT_PREVIEW_DIR
        self.timeout = timeout
        self.esbuild = find_esbuild(self.dir)
        self.modules = self.dir / "node_modules"
        scripts = sorted(self.dir.glob("tailwind-play-*.js"))
        self.tailwind = scripts[-1] if scripts else None
        self._sem = asyncio.Semaphore(concurrency)
        self._cache: OrderedDict[str, PreviewResult] = OrderedDict()
        self._cache_size = cache_size
        self._inflight: dict[str, asyncio.Task] = {}

    @property
    def available(self) -> bool:
        return bool(self.esbuild and self.modules.is_dir() and self.tailwind)

    def tailwind_script(self) -> bytes:
        assert self.tailwind
        return self.tailwind.read_bytes()

    async def build(self, files: dict[str, str]) -> PreviewResult:
        key = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.create_task(self._build_uncached(files))
            self._inflight[key] = task
            task.add_done_callback(lambda _t, k=key: self._inflight.pop(k, None))
        result = await asyncio.shield(task)
        self._cache[key] = result
        while len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return result

    async def _build_uncached(self, files: dict[str, str]) -> PreviewResult:
        async with self._sem:
            with tempfile.TemporaryDirectory(prefix="preview-") as tmp:
                src = Path(tmp) / "src"
                for path, content in files.items():
                    try:
                        norm = normalize_path(path)
                    except PathError:
                        continue  # stored versions are already normalized; never write outside tmp
                    target = src / norm.lstrip("/")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")
                (src / "__entry.tsx").write_text(ENTRY_SRC, encoding="utf-8")
                return await self._run_esbuild(tmp, src)

    async def _run_esbuild(self, tmp: str, src: Path) -> PreviewResult:
        out = Path(tmp) / "out"
        cmd = [
            self.esbuild,
            str(src / "__entry.tsx"),
            "--bundle",
            "--format=iife",
            "--platform=browser",
            "--target=es2020",
            "--minify",
            "--jsx=automatic",
            '--define:process.env.NODE_ENV="production"',
            "--loader:.svg=dataurl",
            "--log-level=error",
            "--color=false",
            "--log-limit=5",
            f"--outdir={out}",
        ]
        # A minimal environment on purpose: the subprocess must never see LLM_API_KEY, DATABASE_URL...
        env = {"PATH": os.environ.get("PATH", ""), "NODE_PATH": str(self.modules), "HOME": tmp}
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=tmp,
        )
        try:
            _, stderr = await asyncio.wait_for(proc.communicate(), self.timeout)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return self._failed([f"构建超过 {int(self.timeout)} 秒，已终止"])

        if proc.returncode != 0:
            text = stderr.decode("utf-8", "replace").replace(tmp + os.sep, "")
            blocks = [b.strip()[:800] for b in _ERROR_SPLIT.split(text.strip()) if b.strip()]
            logger.info("preview build failed: %s", blocks[:1])
            return self._failed(blocks[:5] or ["未知构建错误"])

        js_file, css_file = out / "__entry.js", out / "__entry.css"
        js = js_file.read_text(encoding="utf-8")
        css = css_file.read_text(encoding="utf-8") if css_file.exists() else ""
        if len(js) + len(css) > MAX_BUNDLE_BYTES:
            return self._failed(["构建产物过大"])
        return _result(render_html(js, css), True, [])

    @staticmethod
    def _failed(errors: list[str]) -> PreviewResult:
        return _result(render_error_html(errors), False, errors)
