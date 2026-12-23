import asyncio
import logging
from types import SimpleNamespace

import httpx
import openai
import pytest

from app.llm.base import LLMError
from app.llm.openai_provider import OpenAICompatProvider
from tests.conftest import GOOD_APP, ScriptedLLM, finish, run_events, write


def rate_limit_error() -> openai.RateLimitError:
    req = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
    resp = httpx.Response(429, request=req, json={"error": {"message": "pool exhausted"}})
    return openai.RateLimitError("pool exhausted", response=resp, body=None)


def provider_with(create, delays) -> OpenAICompatProvider:
    p = OpenAICompatProvider(
        base_url="https://example.invalid/v1", api_key="k", retry_delays=delays
    )
    p._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    return p


async def one_chunk_stream():
    yield SimpleNamespace(
        model="m",
        usage=None,
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(content="ok", tool_calls=None), finish_reason="stop"
            )
        ],
    )


async def test_provider_retries_rate_limits_then_succeeds(caplog):
    caplog.set_level(logging.INFO)
    calls = []

    async def create(**kwargs):
        calls.append(1)
        if len(calls) <= 2:
            raise rate_limit_error()
        return one_chunk_stream()

    resp = await provider_with(create, [0, 0]).chat(model="m", messages=[], max_tokens=5)
    assert resp.content == "ok" and len(calls) == 3
    assert caplog.text.count("llm retry") == 2


async def test_provider_gives_up_after_the_last_delay_and_marks_error_retryable():
    calls = []

    async def create(**kwargs):
        calls.append(1)
        raise rate_limit_error()

    with pytest.raises(LLMError) as raised:
        await provider_with(create, [0, 0]).chat(model="m", messages=[], max_tokens=5)
    assert len(calls) == 3 and raised.value.retryable is True


async def test_auth_errors_are_not_retried_and_not_retryable():
    calls = []
    req = httpx.Request("POST", "https://example.invalid")
    resp = httpx.Response(401, request=req, json={"error": {"message": "bad key"}})

    async def create(**kwargs):
        calls.append(1)
        raise openai.AuthenticationError("bad key", response=resp, body=None)

    with pytest.raises(LLMError) as raised:
        await provider_with(create, [0, 0]).chat(model="m", messages=[], max_tokens=5)
    assert len(calls) == 1 and raised.value.retryable is False


async def start(client, prompt="todo app"):
    r = await client.post("/api/projects", json={"prompt": prompt})
    assert r.status_code == 201
    return r.json()


async def test_planner_outage_degrades_instead_of_failing_the_run(env, llm: ScriptedLLM):
    _, client = env
    llm.planner_error = LLMError("模型服务额度已用完或触发限流，请稍后再试", retryable=True)
    llm.queue([write("/App.tsx", GOOD_APP), finish("built without a plan")])
    created = await start(client)
    events = await run_events(client, created["run"]["id"])
    planner = next(e for e in events if e["type"] == "planner.result")
    assert planner["data"]["degraded"] is True and "限流" in planner["data"]["reason"]
    assert events[-1]["type"] == "run.completed"


async def test_non_retryable_planner_error_still_fails_the_run(env, llm: ScriptedLLM):
    _, client = env
    llm.planner_error = LLMError("LLM authentication failed (check LLM_API_KEY)")
    created = await start(client)
    events = await run_events(client, created["run"]["id"])
    assert events[-1]["type"] == "run.failed" and "authentication" in events[-1]["data"]["error"]


async def test_slow_planner_times_out_and_the_run_continues(make_client):
    llm = ScriptedLLM()
    llm.planner_gate = asyncio.Event()  # never released
    llm.queue([write("/App.tsx", GOOD_APP), finish("ok")])
    app, client, ctx = await make_client(llm, planner_timeout_seconds=1)
    try:
        created = await start(client)
        events = await run_events(client, created["run"]["id"])
        planner = next(e for e in events if e["type"] == "planner.result")
        assert planner["data"]["degraded"] is True and "timed out" in planner["data"]["reason"]
        assert events[-1]["type"] == "run.completed"
    finally:
        await client.aclose()
        await ctx.__aexit__(None, None, None)


async def test_missing_entry_is_fixed_in_the_same_engineer_round(env, llm: ScriptedLLM):
    _, client = env
    llm.queue(
        [
            write("/components/Card.tsx", "export const Card = () => null"),
            finish("forgot the entry"),
        ],
        [write("/App.tsx", GOOD_APP), finish("added the entry")],
    )
    created = await start(client)
    events = await run_events(client, created["run"]["id"])
    types = [e["type"] for e in events]
    # no failed check and no Checker retry: finish() was refused while /App.tsx was missing
    assert "checker.retry" not in types
    assert [e["data"]["ok"] for e in events if e["type"] == "checker.result"] == [True]
    assert events[-1]["type"] == "run.completed"
    assert len(llm.engineer_prompts) == 2


async def test_retry_reruns_the_failed_create_on_the_same_project(env, llm: ScriptedLLM):
    _, client = env
    llm.queue([write("/index.tsx", "x"), finish()], [write("/index.tsx", "x"), finish()])
    created = await start(client, "my idea")
    failed = created["run"]["id"]
    assert (await run_events(client, failed))[-1]["type"] == "run.failed"

    llm.turns.clear()
    llm.queue([write("/App.tsx", GOOD_APP), finish("second time lucky")])
    r = await client.post(f"/api/runs/{failed}/retry")
    assert r.status_code == 202 and r.json()["kind"] == "create"
    assert r.json()["project_id"] == created["project"]["id"]
    assert (await run_events(client, r.json()["id"]))[-1]["type"] == "run.completed"

    detail = (await client.get(f"/api/projects/{created['project']['id']}")).json()
    assert detail["current_version"]["number"] == 1
    assert [m["role"] for m in detail["messages"]][:2] == ["user", "system"]  # timeline anchor
    assert llm.engineer_prompts[-1].count("my idea") >= 1  # same request, not a new project


async def test_retry_rules(env, llm: ScriptedLLM):
    app, client = env
    llm.queue([write("/App.tsx", GOOD_APP), finish()])
    created = await start(client)
    ok_run = created["run"]["id"]
    await run_events(client, ok_run)
    # only failed runs can be retried
    assert (await client.post(f"/api/runs/{ok_run}/retry")).status_code == 409

    # a stranger cannot retry someone else's run
    other = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    try:
        assert (await other.post(f"/api/runs/{ok_run}/retry")).status_code == 404
    finally:
        await other.aclose()

    # failed iterate (disallowed import, twice): retry works while the base version is current...
    bad = [write("/App.tsx", 'import axios from "axios";\nexport default 1'), finish()]
    llm.queue(bad, bad)
    pid = created["project"]["id"]
    it = (await client.post(f"/api/projects/{pid}/messages", json={"content": "change"})).json()[
        "run"
    ]
    assert (await run_events(client, it["id"]))[-1]["type"] == "run.failed"
    llm.queue([write("/App.tsx", GOOD_APP + "// v2\n"), finish("ok")])
    again = await client.post(f"/api/runs/{it['id']}/retry")
    assert again.status_code == 202 and again.json()["kind"] == "iterate"
    await run_events(client, again.json()["id"])
    # ...but only the latest run can be retried
    assert (await client.post(f"/api/runs/{it['id']}/retry")).status_code == 409


async def test_retry_is_exempt_from_the_hourly_limit_but_not_the_daily_one(make_client):
    llm = ScriptedLLM()
    bad = [write("/index.tsx", "x"), finish()]
    llm.queue(bad, bad, bad, bad, bad, bad)
    app, client, ctx = await make_client(llm, rate_limit_per_hour=1, daily_run_limit=3)
    try:
        created = await start(client)  # uses the single hourly slot
        run_id = created["run"]["id"]
        assert (await run_events(client, run_id))[-1]["type"] == "run.failed"
        assert (await client.post("/api/projects", json={"prompt": "again"})).status_code == 429

        for _ in range(2):  # retries ignore the hourly limit...
            r = await client.post(f"/api/runs/{run_id}/retry")
            assert r.status_code == 202
            run_id = r.json()["id"]
            await run_events(client, run_id)
        # ...but the global daily cap (3 runs) still applies
        assert (await client.post(f"/api/runs/{run_id}/retry")).status_code == 429
    finally:
        await client.aclose()
        await ctx.__aexit__(None, None, None)


async def test_non_openrouter_vendors_only_get_the_generic_fields():
    seen = {}

    async def create(**kwargs):
        seen.update(kwargs)
        return one_chunk_stream()

    def make(base_url):
        p = OpenAICompatProvider(
            base_url=base_url,
            api_key="k",
            fallbacks=["backup/model"],
            retry_delays=[],
            extra_body={"thinking": {"type": "disabled"}},
        )
        p._client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        )
        return p

    tools = [{"type": "function", "function": {"name": "f", "parameters": {}}}]
    await make("https://api.deepseek.com").chat(
        model="deepseek-flash", messages=[], max_tokens=5, tools=tools
    )
    assert seen["extra_body"] == {"thinking": {"type": "disabled"}}  # no OpenRouter `models`
    assert "parallel_tool_calls" not in seen

    seen.clear()
    await make("https://openrouter.ai/api/v1").chat(
        model="a/b", messages=[], max_tokens=5, tools=tools
    )
    assert seen["extra_body"] == {
        "thinking": {"type": "disabled"},
        "models": ["a/b", "backup/model"],
    }
    assert seen["parallel_tool_calls"] is True


async def test_parallel_tool_calls_can_be_forced_on_or_off():
    seen = {}

    async def create(**kwargs):
        seen.clear()
        seen.update(kwargs)
        return one_chunk_stream()

    def make(base_url, flag):
        p = OpenAICompatProvider(
            base_url=base_url, api_key="k", retry_delays=[], parallel_tool_calls=flag
        )
        p._client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        )
        return p

    tools = [{"type": "function", "function": {"name": "f", "parameters": {}}}]
    await make("https://dashscope.aliyuncs.com/compatible-mode/v1", True).chat(
        model="qwen3.8-flash", messages=[], max_tokens=5, tools=tools
    )
    assert seen["parallel_tool_calls"] is True
    await make("https://openrouter.ai/api/v1", False).chat(
        model="m", messages=[], max_tokens=5, tools=tools
    )
    assert "parallel_tool_calls" not in seen
    await make("https://api.deepseek.com", None).chat(
        model="m", messages=[], max_tokens=5, tools=tools
    )
    assert "parallel_tool_calls" not in seen  # auto = OpenRouter only
