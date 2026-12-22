import httpx
from httpx import ASGITransport

from tests.conftest import GOOD_APP, ScriptedLLM, finish, run_events, write


def turns(n: int) -> list[list]:
    return [[write("/App.tsx", GOOD_APP + f"// {i}\n"), finish()] for i in range(n)]


async def create(client, prompt="app"):
    return await client.post("/api/projects", json={"prompt": prompt})


async def test_owner_hourly_limit_with_retry_after(make_client):
    llm = ScriptedLLM(turns(5))
    app, client, ctx = await make_client(llm, rate_limit_per_hour=2)
    try:
        for _ in range(2):
            r = await create(client)
            assert r.status_code == 201
            await run_events(client, r.json()["run"]["id"])
        r = await create(client)
        assert r.status_code == 429
        assert "上限" in r.json()["detail"] and int(r.headers["retry-after"]) > 0
        # iterate counts too
        pid = (await client.get("/api/projects")).json()[0]["id"]
        assert (
            await client.post(f"/api/projects/{pid}/messages", json={"content": "x"})
        ).status_code == 429
        # another anonymous owner on a different IP is unaffected
        other = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        r = await other.post(
            "/api/projects", json={"prompt": "hi"}, headers={"x-forwarded-for": "9.9.9.9"}
        )
        assert r.status_code == 201
        await run_events(other, r.json()["run"]["id"])
        await other.aclose()
    finally:
        await client.aclose()
        await ctx.__aexit__(None, None, None)


async def test_ip_limit_is_per_ip_and_ignores_spoofed_left_entries(make_client):
    llm = ScriptedLLM(turns(10))
    app, client, ctx = await make_client(llm, rate_limit_per_hour=1)  # IP limit = 3
    clients = []
    try:
        results = []
        for i in range(5):
            # every request is a brand-new anonymous owner from the same real IP; the attacker
            # prepends a random fake address, which must not matter (we trust the rightmost entry)
            c = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
            clients.append(c)
            r = await c.post(
                "/api/projects",
                json={"prompt": "hi"},
                headers={"x-forwarded-for": f"6.6.6.{i}, 5.5.5.5"},
            )
            results.append(r.status_code)
            if r.status_code == 201:
                await run_events(c, r.json()["run"]["id"])
        assert results == [201, 201, 201, 429, 429]
    finally:
        for c in clients:
            await c.aclose()
        await client.aclose()
        await ctx.__aexit__(None, None, None)


async def test_auto_fix_is_exempt_from_user_rate_limit(make_client):
    llm = ScriptedLLM(turns(3))
    app, client, ctx = await make_client(llm, rate_limit_per_hour=1)
    try:
        r = await create(client)
        run_id = r.json()["run"]["id"]
        await run_events(client, run_id)
        fix = await client.post(f"/api/runs/{run_id}/runtime-errors", json={"errors": ["boom"]})
        assert fix.json()["triggered"] is True  # would be 429 if fix runs counted
        await run_events(client, fix.json()["run"]["id"])
    finally:
        await client.aclose()
        await ctx.__aexit__(None, None, None)


async def test_daily_run_limit_is_global_and_covers_fixes(make_client):
    llm = ScriptedLLM(turns(5))
    app, client, ctx = await make_client(llm, daily_run_limit=2, rate_limit_per_hour=100)
    try:
        r = await create(client)
        run_id = r.json()["run"]["id"]
        await run_events(client, run_id)
        fix = await client.post(f"/api/runs/{run_id}/runtime-errors", json={"errors": ["boom"]})
        assert fix.json()["triggered"]
        await run_events(client, fix.json()["run"]["id"])
        r = await create(client)
        assert r.status_code == 429 and "额度" in r.json()["detail"]
        # fixes are blocked too once the global cap is hit
        again = await client.post(
            f"/api/runs/{fix.json()['run']['id']}/runtime-errors", json={"errors": ["boom"]}
        )
        assert again.status_code == 429
    finally:
        await client.aclose()
        await ctx.__aexit__(None, None, None)


async def test_daily_budget_from_token_usage(make_client):
    llm = ScriptedLLM(turns(3))
    # scripted runs use 110 in / 220 out tokens: at $1000/M that is ~$0.33 per run
    app, client, ctx = await make_client(
        llm,
        daily_budget_usd=0.5,
        llm_price_in_per_m=1000,
        llm_price_out_per_m=1000,
        rate_limit_per_hour=100,
    )
    try:
        statuses = []
        for _ in range(3):
            r = await create(client)
            statuses.append(r.status_code)
            if r.status_code == 201:
                await run_events(client, r.json()["run"]["id"])
        assert statuses == [201, 201, 429]  # 0.33 < 0.5, 0.66 >= 0.5
        assert "预算" in r.json()["detail"]
    finally:
        await client.aclose()
        await ctx.__aexit__(None, None, None)


async def test_free_model_mode_zero_prices_never_trips_budget(make_client):
    llm = ScriptedLLM(turns(3))
    app, client, ctx = await make_client(
        llm,
        daily_budget_usd=0.01,
        llm_price_in_per_m=0,
        llm_price_out_per_m=0,
        rate_limit_per_hour=100,
    )
    try:
        for _ in range(3):
            r = await create(client)
            assert r.status_code == 201
            await run_events(client, r.json()["run"]["id"])
    finally:
        await client.aclose()
        await ctx.__aexit__(None, None, None)
