import asyncio
import json
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from httpx import ASGITransport

from app.config import Settings
from app.llm.base import (
    LLMResponse,
    StreamCallback,
    ToolCall,
    ToolCallDelta,
    ToolCallDone,
    Usage,
)
from app.main import create_app

GOOD_APP = (
    'import { Plus } from "lucide-react";\n'
    "export default function App() { return <div><Plus /> hi</div>; }\n"
)
PLAN = {
    "title": "Todo Pro",
    "summary": "A todo app",
    "features": ["add", "remove"],
    "components": ["App"],
    "data_model": [],
    "ui_style": "clean",
    "language": "en",
}


def write(path: str, content: str, id: str | None = None) -> ToolCall:
    return ToolCall(id or f"w{path}", "write_file", json.dumps({"path": path, "content": content}))


def finish(summary: str = "done") -> ToolCall:
    return ToolCall("fin", "finish", json.dumps({"summary": summary}))


class ScriptedLLM:
    """Fake LLMProvider. Each engineer call pops the next scripted turn (a list of ToolCalls)."""

    def __init__(self, turns: list[list[ToolCall]] | None = None, planner_reply: str | None = None):
        self.turns = list(turns or [])
        self.planner_reply = planner_reply if planner_reply is not None else json.dumps(PLAN)
        self.gate: asyncio.Event | None = None  # when set, engineer calls wait for it
        self.engineer_prompts: list[str] = []
        self.planner_error: Exception | None = None  # raised by the Planner call
        self.planner_gate: asyncio.Event | None = None  # Planner waits for it (simulates slowness)

    def queue(self, *turns: list[ToolCall]) -> None:
        self.turns.extend(turns)

    async def chat(
        self,
        *,
        model: str,
        messages: list[dict],
        max_tokens: int,
        tools: list[dict] | None = None,
        on_event: StreamCallback | None = None,
    ) -> LLMResponse:
        if not tools:
            if self.planner_gate:
                await self.planner_gate.wait()
            if self.planner_error:
                raise self.planner_error
            return LLMResponse(
                content=self.planner_reply, usage=Usage(10, 20), finish_reason="stop"
            )
        self.engineer_prompts.append(messages[1]["content"])
        if self.gate:
            await self.gate.wait()
        calls = self.turns.pop(0)
        if on_event:
            for i, c in enumerate(calls):
                await on_event(ToolCallDelta(i, c.name, c.arguments))
                await on_event(ToolCallDone(c))
        return LLMResponse(tool_calls=calls, usage=Usage(100, 200), finish_reason="tool_calls")


@pytest.fixture
def llm() -> ScriptedLLM:
    return ScriptedLLM()


@pytest.fixture
def make_client(tmp_path) -> Callable[..., AsyncIterator]:
    async def factory(llm: ScriptedLLM, **overrides):
        # _env_file=None: tests must never pick up the developer's real .env (keys, limits, models).
        settings = Settings(
            _env_file=None, database_url=f"sqlite+aiosqlite:///{tmp_path}/test.db", **overrides
        )
        app = create_app(settings, llm=llm)
        ctx = app.router.lifespan_context(app)
        await ctx.__aenter__()
        client = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        return app, client, ctx

    return factory


@pytest.fixture
async def env(make_client, llm):
    app, client, ctx = await make_client(llm)
    yield app, client
    await client.aclose()
    await ctx.__aexit__(None, None, None)


def parse_sse(body: str) -> list[dict]:
    events = []
    for block in body.split("\n\n"):
        fields = dict(
            line.split(": ", 1)
            for line in block.splitlines()
            if ": " in line and not line.startswith(":")
        )
        if "event" in fields:
            events.append(
                {
                    "seq": int(fields["id"]),
                    "type": fields["event"],
                    "data": json.loads(fields["data"]),
                }
            )
    return events


async def run_events(client: httpx.AsyncClient, run_id: str, **params) -> list[dict]:
    """Blocks until the run reaches a terminal event (the SSE stream ends there)."""
    r = await client.get(f"/api/runs/{run_id}/events", params=params, timeout=10)
    assert r.status_code == 200
    return parse_sse(r.text)
