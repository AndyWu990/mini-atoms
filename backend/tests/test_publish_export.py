import io
import json
import zipfile

import httpx
from httpx import ASGITransport

from tests.conftest import GOOD_APP, ScriptedLLM, finish, run_events, write


async def make_project(client, llm, files=None):
    llm.queue([write("/App.tsx", GOOD_APP), *(files or []), finish("v1 summary")])
    r = await client.post("/api/projects", json={"prompt": "todo app"})
    await run_events(client, r.json()["run"]["id"])
    return r.json()["project"]["id"]


async def test_publish_is_a_pinned_snapshot_and_public(env, llm: ScriptedLLM):
    app, client = env
    pid = await make_project(client, llm)

    pub = (await client.post(f"/api/projects/{pid}/publish")).json()
    slug = pub["slug"]
    assert len(slug) == 8 and pub["version_number"] == 1

    anon = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        page = (await anon.get(f"/api/p/{slug}")).json()
        assert page["files"]["/App.tsx"] == GOOD_APP and page["version_number"] == 1
        assert page["title"] == "Todo Pro" and "owner" not in json.dumps(page)

        # iterate to v2: the public page keeps showing v1 until re-published
        llm.queue([write("/App.tsx", GOOD_APP + "// v2\n"), finish("v2 summary")])
        r = await client.post(f"/api/projects/{pid}/messages", json={"content": "tweak"})
        await run_events(client, r.json()["run"]["id"])
        assert (await anon.get(f"/api/p/{slug}")).json()["version_number"] == 1

        again = (await client.post(f"/api/projects/{pid}/publish")).json()
        assert again["slug"] == slug and again["version_number"] == 2  # stable URL
        assert (await anon.get(f"/api/p/{slug}")).json()["version_number"] == 2

        # strangers cannot publish or unpublish someone else's project
        assert (await anon.post(f"/api/projects/{pid}/publish")).status_code == 404
        assert (await anon.delete(f"/api/projects/{pid}/publish")).status_code == 404

        assert (await client.delete(f"/api/projects/{pid}/publish")).status_code == 204
        assert (await anon.get(f"/api/p/{slug}")).status_code == 404
        assert (await anon.get("/api/p/doesnotexist")).status_code == 404
    finally:
        await anon.aclose()


async def test_publish_requires_a_version(env, llm: ScriptedLLM):
    _, client = env
    llm.queue([write("/index.tsx", "x"), finish()], [write("/index.tsx", "x"), finish()])
    r = await client.post("/api/projects", json={"prompt": "x"})
    await run_events(client, r.json()["run"]["id"])  # fails: nothing valid written
    pid = r.json()["project"]["id"]
    assert (await client.post(f"/api/projects/{pid}/publish")).status_code == 409
    assert (await client.get(f"/api/projects/{pid}/export")).status_code == 409


async def test_export_is_a_runnable_vite_project(env, llm: ScriptedLLM):
    app, client = env
    pid = await make_project(
        client, llm, [write("/components/Card.tsx", "export const Card = () => null")]
    )

    r = await client.get(f"/api/projects/{pid}/export")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert 'filename="todo-pro-v1.zip"' in r.headers["content-disposition"]

    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    root = "todo-pro/"
    for expected in [
        "package.json",
        "index.html",
        "README.md",
        "vite.config.ts",
        "tailwind.config.js",
        "postcss.config.js",
        "tsconfig.json",
        "src/main.tsx",
        "src/index.css",
        "src/App.tsx",
        "src/components/Card.tsx",
    ]:
        assert root + expected in names, expected
    assert z.read(root + "src/App.tsx").decode() == GOOD_APP
    pkg = json.loads(z.read(root + "package.json"))
    assert {"react", "react-dom", "lucide-react", "recharts", "date-fns"} <= set(
        pkg["dependencies"]
    )
    assert pkg["scripts"]["dev"] == "vite"

    other = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        assert (await other.get(f"/api/projects/{pid}/export")).status_code == 404
    finally:
        await other.aclose()
