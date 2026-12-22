from sqlalchemy import func, select

from app.agent.types import RunContext
from app.models import Message, Project, Version


class SaveVersionStep:
    name = "save"

    async def run(self, ctx: RunContext) -> None:
        async with ctx.sessionmaker() as s:
            number = (
                await s.scalar(
                    select(func.max(Version.number)).where(Version.project_id == ctx.project_id)
                )
                or 0
            ) + 1
            version = Version(
                project_id=ctx.project_id,
                run_id=ctx.run_id,
                number=number,
                files=dict(ctx.files),
                summary=ctx.summary,
                fix_attempts=ctx.base_fix_attempts + (1 if ctx.kind == "fix" else 0),
            )
            s.add(version)
            await s.flush()

            project = await s.get(Project, ctx.project_id)
            project.current_version_id = version.id
            if ctx.kind == "create" and ctx.spec and ctx.spec.get("title"):
                project.title = ctx.spec["title"][:200]
            s.add(
                Message(
                    project_id=ctx.project_id,
                    run_id=ctx.run_id,
                    role="assistant",
                    content=ctx.summary,
                )
            )
            await s.commit()
            ctx.version_id, ctx.version_number = version.id, number

        await ctx.emit(
            "version.saved",
            version_id=ctx.version_id,
            number=ctx.version_number,
            summary=ctx.summary,
            files=sorted(ctx.files),
        )
