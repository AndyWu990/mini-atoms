import os
import stat
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport

from app.services.preview import PreviewBuilder
from tests.conftest import GOOD_APP, ScriptedLLM, finish, run_events, write

REAL = PreviewBuilder()
needs_esbuild = pytest.mark.skipif(
    not REAL.available, reason="run `npm ci` in backend/preview to enable the esbuild tests"
)

APP = """import { useState } from "react";
import { Plus } from "lucide-react";
export default function App() {
  const [n, setN] = useState(0);
  return <button className="p-2" onClick={() => setN(n + 1)}><Plus size={16} /> clicked {n}</button>;
}
"""


def fake_preview_dir(tmp_path: Path, script: str) -> Path:
    """A preview dir whose `esbuild` is a shell script, to test the plumbing without the real one."""
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "tailwind-play-0.js").write_text("/* tailwind */")
    exe = tmp_path / "fake-esbuild"
    exe.write_text("#!/bin/sh\n" + script)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    os.environ["ESBUILD_BIN"] = str(exe)
    return tmp_path


@needs_esbuild
async def test_builds_a_self_contained_html_document():
    b = PreviewBuilder()
    r = await b.build({"/App.tsx": APP})
    html = r.html.decode()
    assert r.ok and '<div id="root"></div>' in html and "mini-atoms-preview" in html
    assert "/api/preview-assets/tailwind.js" in html  # served from our own origin, not a CDN
    assert "cdn.tailwindcss.com" not in html and "codesandbox" not in html
    assert (await b.build({"/App.tsx": APP})) is r  # cached


@needs_esbuild
async def test_build_errors_are_reported_with_file_and_position():
    r = await PreviewBuilder().build(
        {"/App.tsx": "export default function App() { return <div>{ </div>; }"}
    )
    assert not r.ok and "src/App.tsx:1" in r.errors[0]
    assert "构建失败" in r.html.decode()  # the iframe shows the error and reports it to the parent


@needs_esbuild
async def test_missing_modules_fail_cleanly():
    r = await PreviewBuilder().build(
        {"/App.tsx": 'import x from "./nope";\nexport default () => x;'}
    )
    assert not r.ok and "Could not resolve" in r.errors[0]


@needs_esbuild
async def test_script_tags_inside_the_app_cannot_break_out_of_the_document():
    evil = 'export default function App() { return <pre>{"</script><script>alert(1)</script>"}</pre>; }'
    html = (await PreviewBuilder().build({"/App.tsx": evil})).html.decode()
    # our template has exactly three closing script tags (bridge, tailwind, app bundle)...
    assert html.count("</script>") == 3
    # ...and the app's own text only appears in its escaped form, inside a JS string
    assert "<\\/script><script>alert(1)<\\/script>" in html


async def test_the_build_subprocess_does_not_inherit_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-super-secret")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@host/db")
    dump = tmp_path / "child-env.txt"
    d = fake_preview_dir(tmp_path, f"env > {dump}\nexit 1\n")
    try:
        await PreviewBuilder(d).build({"/App.tsx": "x"})
    finally:
        os.environ.pop("ESBUILD_BIN", None)
    seen = dump.read_text()
    assert "NODE_PATH=" in seen  # we do pass what esbuild needs...
    assert "sk-super-secret" not in seen and "DATABASE_URL" not in seen  # ...and nothing else


async def test_a_hanging_build_is_killed(tmp_path):
    d = fake_preview_dir(tmp_path, "sleep 30\n")
    try:
        r = await PreviewBuilder(d, timeout=0.4).build({"/App.tsx": "x"})
    finally:
        os.environ.pop("ESBUILD_BIN", None)
    assert not r.ok and "超过" in r.errors[0]


def test_unavailable_when_nothing_is_installed(tmp_path):
    assert PreviewBuilder(tmp_path / "empty").available is False


async def make_published(client, llm):
    llm.queue([write("/App.tsx", APP), finish("done")])
    created = (await client.post("/api/projects", json={"prompt": "x"})).json()
    await run_events(client, created["run"]["id"])
    detail = (await client.get(f"/api/projects/{created['project']['id']}")).json()
    return created["project"]["id"], detail["current_version"]["id"]


@needs_esbuild
async def test_preview_endpoint_is_sandboxed_and_access_controlled(env, llm: ScriptedLLM):
    app, client = env
    pid, vid = await make_published(client, llm)

    r = await client.get(f"/api/preview/{vid}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    csp = r.headers["content-security-policy"]
    assert "sandbox" in csp and "allow-scripts" in csp and "allow-same-origin" not in csp
    assert 'id="root"' in r.text

    stranger = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        assert (await stranger.get(f"/api/preview/{vid}")).status_code == 404  # private
        assert (await stranger.get("/api/preview/nope")).status_code == 404

        slug = (await client.post(f"/api/projects/{pid}/publish")).json()["slug"]
        assert (await stranger.get(f"/api/preview/{vid}")).status_code == 200  # now published
        pub = await stranger.get(f"/api/p/{slug}/preview")
        assert (
            pub.status_code == 200
            and "allow-same-origin" not in pub.headers["content-security-policy"]
        )

        await client.delete(f"/api/projects/{pid}/publish")
        assert (await stranger.get(f"/api/p/{slug}/preview")).status_code == 404
        assert (await stranger.get(f"/api/preview/{vid}")).status_code == 404
    finally:
        await stranger.aclose()


@needs_esbuild
async def test_preview_is_gzipped_on_request_and_tailwind_is_served_locally(env, llm: ScriptedLLM):
    _, client = env
    _, vid = await make_published(client, llm)
    r = await client.get(f"/api/preview/{vid}", headers={"accept-encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and 'id="root"' in r.text  # httpx decodes it
    tw = await client.get("/api/preview-assets/tailwind.js")
    assert (
        tw.status_code == 200
        and "javascript" in tw.headers["content-type"]
        and len(tw.content) > 100_000
    )


async def test_preview_endpoints_answer_503_when_the_server_has_no_esbuild(
    make_client, llm: ScriptedLLM, tmp_path
):
    app, client, ctx = await make_client(llm, preview_dir=str(tmp_path / "missing"))
    try:
        llm.queue([write("/App.tsx", GOOD_APP), finish("ok")])
        created = (await client.post("/api/projects", json={"prompt": "x"})).json()
        await run_events(client, created["run"]["id"])
        vid = (await client.get(f"/api/projects/{created['project']['id']}")).json()[
            "current_version"
        ]["id"]
        assert (await client.get(f"/api/preview/{vid}")).status_code == 503
        assert (await client.get("/api/preview-assets/tailwind.js")).status_code == 503
    finally:
        await client.aclose()
        await ctx.__aexit__(None, None, None)
