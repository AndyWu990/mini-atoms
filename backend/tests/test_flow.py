import asyncio
import logging

from tests.conftest import GOOD_APP, ScriptedLLM, finish, parse_sse, run_events, write


async def create_project(client, prompt="build a todo app"):
    r = await client.post("/api/projects", json={"prompt": prompt})
    assert r.status_code == 201, r.text
    return r.json()


async def test_create_flow_and_sse_replay(env, llm: ScriptedLLM):
    _, client = env
    llm.queue([write("/App.tsx", GOOD_APP), finish("Built a todo app")])
    created = await create_project(client)
    run_id = created["run"]["id"]

    events = await run_events(client, run_id)
    types = [e["type"] for e in events]
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert types[0] == "run.started" and types[-1] == "run.completed"
    for expected in [
        "planner.result",
        "file.writing",
        "file.written",
        "checker.result",
        "version.saved",
    ]:
        assert expected in types
    assert [e["data"]["step"] for e in events if e["type"] == "step.started"] == [
        "planner",
        "engineer",
        "checker",
    ]

    # Reconnect: full replay, partial replay via ?after=, and via Last-Event-ID.
    assert [e["seq"] for e in await run_events(client, run_id)] == [e["seq"] for e in events]
    tail = await run_events(client, run_id, after=3)
    assert [e["seq"] for e in tail] == [e["seq"] for e in events if e["seq"] > 3]
    r = await client.get(
        f"/api/runs/{run_id}/events", headers={"Last-Event-ID": str(events[-2]["seq"])}
    )
    assert [e["type"] for e in parse_sse(r.text)] == ["run.completed"]

    detail = (await client.get(f"/api/projects/{created['project']['id']}")).json()
    assert detail["project"]["title"] == "Todo Pro"
    assert detail["current_version"]["number"] == 1
    assert detail["current_version"]["files"]["/App.tsx"] == GOOD_APP
    assert detail["active_run"] is None
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
    run = detail["runs"][0]
    assert run["status"] == "succeeded" and run["tokens_in"] == 110 and run["tokens_out"] == 220

    listed = (await client.get("/api/projects")).json()
    assert [p["id"] for p in listed] == [created["project"]["id"]]


async def test_live_tail_receives_events_as_they_happen(env, llm: ScriptedLLM):
    _, client = env
    llm.gate = asyncio.Event()
    llm.queue([write("/App.tsx", GOOD_APP), finish()])
    created = await create_project(client)

    stream_task = asyncio.create_task(run_events(client, created["run"]["id"]))
    await asyncio.sleep(0.3)
    assert not stream_task.done()  # engineer is blocked, stream is open
    llm.gate.set()
    events = await asyncio.wait_for(stream_task, 10)
    assert events[-1]["type"] == "run.completed"


async def test_checker_feeds_back_to_engineer_once(env, llm: ScriptedLLM):
    _, client = env
    bad = 'import axios from "axios";\nexport default function App() { return null }'
    llm.queue([write("/App.tsx", bad), finish()], [write("/App.tsx", GOOD_APP), finish("fixed")])
    created = await create_project(client)
    events = await run_events(client, created["run"]["id"])
    types = [e["type"] for e in events]
    assert "checker.retry" in types and types[-1] == "run.completed"
    checks = [e["data"]["ok"] for e in events if e["type"] == "checker.result"]
    assert checks == [False, True]
    assert "axios" in llm.engineer_prompts[1]  # issues were passed back


async def test_run_fails_when_checker_fails_twice(env, llm: ScriptedLLM, caplog):
    caplog.set_level(logging.INFO)
    _, client = env
    bad = write("/App.tsx", 'import axios from "axios";\nexport default 1')
    llm.queue([bad, finish()], [bad, finish()])
    created = await create_project(client)
    events = await run_events(client, created["run"]["id"])
    assert events[-1]["type"] == "run.failed" and "axios" in events[-1]["data"]["error"]
    detail = (await client.get(f"/api/projects/{created['project']['id']}")).json()
    assert detail["current_version"] is None and detail["runs"][0]["status"] == "failed"
    # the failure reason must also reach the server logs (users only see a short message)
    assert "failed:" in caplog.text and "axios" in caplog.text


async def test_planner_garbage_degrades_gracefully(make_client):
    llm = ScriptedLLM(planner_reply="sorry, no JSON here")
    llm.queue([write("/App.tsx", GOOD_APP), finish()])
    app, client, ctx = await make_client(llm)
    try:
        created = await create_project(client, "make a pomodoro timer")
        events = await run_events(client, created["run"]["id"])
        planner = next(e for e in events if e["type"] == "planner.result")
        assert planner["data"]["degraded"] is True and events[-1]["type"] == "run.completed"
    finally:
        await client.aclose()
        await ctx.__aexit__(None, None, None)


async def test_rejected_tool_writes_are_reported(env, llm: ScriptedLLM):
    _, client = env
    llm.queue(
        [write("/index.tsx", "x"), write("/../evil.ts", "x"), write("/App.tsx", GOOD_APP), finish()]
    )
    created = await create_project(client)
    events = await run_events(client, created["run"]["id"])
    rejected = [e["data"] for e in events if e["type"] == "file.rejected"]
    assert [r["path"] for r in rejected] == ["/index.tsx", "/../evil.ts"]
    # files the sandbox provides anyway are flagged so the UI does not warn about them
    assert [bool(r.get("silent")) for r in rejected] == [True, False]
    assert events[-1]["type"] == "run.completed"


async def test_iterate_uses_existing_files_and_one_active_run(env, llm: ScriptedLLM):
    _, client = env
    llm.queue([write("/App.tsx", GOOD_APP), finish()])
    created = await create_project(client)
    pid = created["project"]["id"]
    await run_events(client, created["run"]["id"])

    llm.gate = asyncio.Event()
    llm.queue(
        [write("/components/Btn.tsx", "export const Btn = () => null"), finish("added button")]
    )
    r = await client.post(f"/api/projects/{pid}/messages", json={"content": "add a button"})
    assert r.status_code == 202
    run2 = r.json()["run"]
    r = await client.post(f"/api/projects/{pid}/messages", json={"content": "another"})
    assert r.status_code == 409  # a run is already active
    llm.gate.set()
    assert (await run_events(client, run2["id"]))[-1]["type"] == "run.completed"

    assert GOOD_APP in llm.engineer_prompts[1] and "add a button" in llm.engineer_prompts[1]
    detail = (await client.get(f"/api/projects/{pid}")).json()
    assert detail["current_version"]["number"] == 2
    assert set(detail["current_version"]["files"]) == {"/App.tsx", "/components/Btn.tsx"}
    assert [v["number"] for v in detail["versions"]] == [2, 1]


async def test_restore_creates_new_version(env, llm: ScriptedLLM):
    _, client = env
    llm.queue(
        [write("/App.tsx", GOOD_APP), finish()], [write("/App.tsx", GOOD_APP + "// v2\n"), finish()]
    )
    created = await create_project(client)
    pid = created["project"]["id"]
    await run_events(client, created["run"]["id"])
    r = await client.post(f"/api/projects/{pid}/messages", json={"content": "tweak"})
    await run_events(client, r.json()["run"]["id"])

    detail = (await client.get(f"/api/projects/{pid}")).json()
    v1 = next(v for v in detail["versions"] if v["number"] == 1)
    r = await client.post(f"/api/projects/{pid}/versions/{v1['id']}/restore")
    assert r.status_code == 200 and r.json()["number"] == 3
    detail = (await client.get(f"/api/projects/{pid}")).json()
    assert detail["current_version"]["files"]["/App.tsx"] == GOOD_APP
    assert len(detail["versions"]) == 3
    assert (await client.post(f"/api/projects/{pid}/versions/nope/restore")).status_code == 404
    got = (await client.get(f"/api/projects/{pid}/versions/{v1['id']}")).json()
    assert got["number"] == 1 and got["files"]["/App.tsx"] == GOOD_APP
    assert (await client.get(f"/api/projects/{pid}/versions/nope")).status_code == 404


async def test_runtime_errors_trigger_at_most_two_fixes(env, llm: ScriptedLLM):
    _, client = env
    llm.queue([write("/App.tsx", GOOD_APP), finish()])
    created = await create_project(client)
    pid, run_id = created["project"]["id"], created["run"]["id"]
    await run_events(client, run_id)

    errors = {"errors": [{"message": "x is not defined", "file": "/App.tsx", "line": 3}]}
    triggered = []
    last_run = run_id
    for i in range(3):
        llm.queue([write("/App.tsx", GOOD_APP + f"// fix{i}\n"), finish(f"fix {i}")])
        r = await client.post(f"/api/runs/{last_run}/runtime-errors", json=errors)
        assert r.status_code == 200
        body = r.json()
        triggered.append(body["triggered"] or body["reason"])
        if body["triggered"]:
            last_run = body["run"]["id"]
            assert body["run"]["kind"] == "fix"
            await run_events(client, last_run)
    assert triggered == [True, True, "limit_reached"]
    assert "x is not defined" in llm.engineer_prompts[1] and "/App.tsx:3" in llm.engineer_prompts[1]

    # The first run's version is no longer current -> ignored.
    r = await client.post(f"/api/runs/{run_id}/runtime-errors", json=errors)
    assert r.json() == {"triggered": False, "reason": "stale_version", "run": None}
    detail = (await client.get(f"/api/projects/{pid}")).json()
    assert detail["current_version"]["number"] == 3


async def test_runtime_errors_while_run_active(env, llm: ScriptedLLM):
    _, client = env
    llm.queue([write("/App.tsx", GOOD_APP), finish()])
    created = await create_project(client)
    await run_events(client, created["run"]["id"])
    llm.gate = asyncio.Event()
    llm.queue([write("/App.tsx", GOOD_APP + "//\n"), finish()])
    errors = {"errors": ["boom"]}
    first = (
        await client.post(f"/api/runs/{created['run']['id']}/runtime-errors", json=errors)
    ).json()
    assert first["triggered"]
    again = (
        await client.post(f"/api/runs/{created['run']['id']}/runtime-errors", json=errors)
    ).json()
    assert again["reason"] in ("run_in_progress", "stale_version")
    llm.gate.set()
    await run_events(client, first["run"]["id"])


async def test_owner_isolation(env, llm: ScriptedLLM):
    app, client = env
    import httpx
    from httpx import ASGITransport

    llm.queue([write("/App.tsx", GOOD_APP), finish()])
    created = await create_project(client)
    await run_events(client, created["run"]["id"])
    assert "owner_id" in client.cookies

    other = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        pid, rid = created["project"]["id"], created["run"]["id"]
        assert (await other.get(f"/api/projects/{pid}")).status_code == 404
        assert (await other.get(f"/api/runs/{rid}/events")).status_code == 404
        assert (
            await other.post(f"/api/projects/{pid}/messages", json={"content": "x"})
        ).status_code == 404
        assert (await other.get("/api/projects")).json() == []
    finally:
        await other.aclose()


async def test_run_timeout(make_client):
    llm = ScriptedLLM()
    llm.gate = asyncio.Event()  # never released
    llm.queue([write("/App.tsx", GOOD_APP), finish()])
    app, client, ctx = await make_client(llm, run_timeout_seconds=1)
    try:
        created = await create_project(client)
        events = await run_events(client, created["run"]["id"])
        assert events[-1]["type"] == "run.failed" and "超时" in events[-1]["data"]["error"]
        # the project is usable again
        run = (await client.get(f"/api/runs/{created['run']['id']}")).json()
        assert run["status"] == "failed"
    finally:
        await client.aclose()
        await ctx.__aexit__(None, None, None)


async def test_validation(env):
    _, client = env
    assert (await client.post("/api/projects", json={"prompt": "   "})).status_code == 422
    assert (await client.post("/api/projects", json={})).status_code == 422
    assert (await client.get("/api/health")).json() == {"status": "ok"}
