"""Agent pipelines.

A pipeline is just an ordered list of `Step`s sharing a `RunContext`. To add a step (e.g. a
reviewer or a screenshot-based visual check) implement `Step.run(ctx)` and put it in the list.
"""

from app.agent.checker import CheckerStep
from app.agent.engineer import EngineerStep
from app.agent.planner import PlannerStep
from app.agent.save import SaveVersionStep
from app.agent.types import AgentError, RunContext, Step


class EngineerWithCheckStep:
    """Engineer -> Checker; on failure feed the issues back to the Engineer (bounded retries)."""

    name = "engineer_check"

    def __init__(self) -> None:
        self.engineer = EngineerStep()
        self.checker = CheckerStep()

    async def run(self, ctx: RunContext) -> None:
        retries = ctx.settings.checker_max_retries
        for attempt in range(retries + 1):
            await self.engineer.run(ctx)
            result = await self.checker.run(ctx)
            if result.ok:
                ctx.issues = []
                return
            if attempt == retries:
                raise AgentError(
                    "Generated code failed validation after a retry: "
                    + "; ".join(result.issues[:5])
                )
            ctx.issues = result.issues
            await ctx.emit("checker.retry", attempt=attempt + 1, issues=result.issues)


def pipeline_for(kind: str) -> list[Step]:
    if kind == "create":
        return [PlannerStep(), EngineerWithCheckStep(), SaveVersionStep()]
    if kind in ("iterate", "fix"):
        return [EngineerWithCheckStep(), SaveVersionStep()]
    raise ValueError(f"unknown run kind: {kind}")


async def run_pipeline(ctx: RunContext) -> None:
    for step in pipeline_for(ctx.kind):
        await step.run(ctx)
