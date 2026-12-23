import asyncio
import json
import re

from pydantic import BaseModel, Field, ValidationError

from app.agent.prompts import PLANNER_SYSTEM
from app.agent.types import RunContext
from app.llm.base import LLMError


class PlannerSpec(BaseModel):
    model_config = {"extra": "ignore"}

    title: str = Field(default="Untitled app", max_length=80)
    summary: str = ""
    features: list[str] = []
    components: list[str] = []
    data_model: list[dict] = []
    ui_style: str = ""
    language: str = ""


def parse_spec(text: str) -> PlannerSpec | None:
    """Extract the first JSON object from a model reply (tolerates fences / chatter)."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return PlannerSpec.model_validate(json.loads(text[start : end + 1]))
    except (json.JSONDecodeError, ValidationError):
        return None


class PlannerStep:
    name = "planner"

    async def run(self, ctx: RunContext) -> None:
        await ctx.emit("step.started", step=self.name, label="Planning the app")
        messages = [
            {"role": "system", "content": PLANNER_SYSTEM},
            {"role": "user", "content": f"User request:\n{ctx.request}"},
        ]
        spec: PlannerSpec | None = None
        reason = ""
        try:
            async with asyncio.timeout(ctx.settings.planner_timeout_seconds):
                for _ in range(2):  # one retry on malformed JSON
                    resp = await ctx.llm.chat(
                        model=ctx.settings.llm_model_planner,
                        messages=messages,
                        max_tokens=ctx.settings.max_tokens_planner,
                    )
                    ctx.usage.add(resp.usage)
                    spec = parse_spec(resp.content)
                    if spec:
                        break
                    messages += [
                        resp.to_message(),
                        {
                            "role": "user",
                            "content": "That was not valid JSON. Reply with the JSON object only.",
                        },
                    ]
        except TimeoutError:
            reason = "planner timed out"
        except LLMError as e:
            if not e.retryable:  # e.g. bad API key: the Engineer would fail the same way
                raise
            reason = str(e)

        degraded = spec is None
        if spec is None:  # planner is a nice-to-have: fall back to the raw request
            spec = PlannerSpec(
                title=ctx.request.strip().splitlines()[0][:30], summary=ctx.request[:300]
            )
        ctx.spec = spec.model_dump()
        await ctx.emit("planner.result", spec=ctx.spec, degraded=degraded, reason=reason)
