"""Run execution: one asyncio background task per run, bounded by a semaphore.

`RunExecutor` is the extension point: today `InProcessExecutor` schedules an asyncio task in the
API process; to scale out, implement the same interface by enqueueing `run_id` to a queue (Redis,
SQS, ...) and call `execute_run` from a worker process. Everything a worker needs is in the DB.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.agent.pipeline import run_pipeline
from app.agent.types import AgentError, RunContext
from app.config import Settings
from app.events import EventBus, EventEmitter
from app.llm.base import LLMError, LLMProvider
from app.models import RUN_ACTIVE, Message, Run, RunEvent, Version

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 6


class RunExecutor(Protocol):
    def submit(self, run_id: str) -> None: ...
    async def shutdown(self) -> None: ...


@dataclass
class ExecutionDeps:
    settings: Settings
    sessionmaker: async_sessionmaker
    bus: EventBus
    llm: LLMProvider


class InProcessExecutor:
    def __init__(self, deps: ExecutionDeps):
        self._deps = deps
        self._semaphore = asyncio.Semaphore(deps.settings.max_concurrent_runs)
        self._tasks: set[asyncio.Task] = set()

    def submit(self, run_id: str) -> None:
        task = asyncio.create_task(self._run(run_id), name=f"run-{run_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, run_id: str) -> None:
        try:
            async with self._semaphore:
                await execute_run(self._deps, run_id)
        except asyncio.CancelledError:
            raise
        except Exception:  # last resort; execute_run already handles expected failures
            logger.exception("run %s crashed", run_id)

    async def shutdown(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)


async def execute_run(deps: ExecutionDeps, run_id: str) -> None:
    sm, settings = deps.sessionmaker, deps.settings

    async with sm() as s:
        run = await s.get(Run, run_id)
        if run is None or run.status != "queued":
            return
        base_files: dict[str, str] = {}
        base_fix_attempts = 0
        if run.base_version_id:
            base = await s.get(Version, run.base_version_id)
            if base:
                base_files, base_fix_attempts = dict(base.files), base.fix_attempts
        rows = await s.execute(
            select(Message.role, Message.content)
            .where(Message.project_id == run.project_id, Message.role.in_(("user", "assistant")))
            .order_by(Message.id.desc())
            .limit(HISTORY_LIMIT)
        )
        history = [{"role": r, "content": c} for r, c in reversed(rows.all())]
        run.status, run.started_at = "running", datetime.now(UTC)
        project_id, kind, request = run.project_id, run.kind, run.request
        await s.commit()

    emitter = await EventEmitter.create(run_id, sm, deps.bus)
    ctx = RunContext(
        run_id=run_id,
        project_id=project_id,
        kind=kind,
        request=request,
        settings=settings,
        llm=deps.llm,
        emitter=emitter,
        sessionmaker=sm,
        files=base_files,
        history=history,
        base_fix_attempts=base_fix_attempts,
    )
    await ctx.emit("run.started", kind=kind)

    error: str | None = None
    try:
        async with asyncio.timeout(settings.run_timeout_seconds):
            await run_pipeline(ctx)
    except TimeoutError:
        error = f"生成超时（超过 {settings.run_timeout_seconds} 秒），请简化需求后重试"
    except (AgentError, LLMError) as e:
        error = str(e)
        logger.warning("run %s (%s) failed: %s", run_id, kind, error)
    except Exception as e:
        logger.exception("run %s failed unexpectedly", run_id)
        error = f"Unexpected error ({type(e).__name__})"

    logger.info(
        "run %s (%s) %s tokens_in=%d tokens_out=%d",
        run_id,
        kind,
        "failed" if error else "succeeded",
        ctx.usage.input_tokens,
        ctx.usage.output_tokens,
    )

    # Final status and the terminal event commit atomically, so a reader that sees a terminal
    # status is guaranteed to also see the terminal event.
    async with sm() as s:
        run = await s.get(Run, run_id)
        run.status = "failed" if error else "succeeded"
        run.error = error
        run.tokens_in, run.tokens_out = ctx.usage.input_tokens, ctx.usage.output_tokens
        run.finished_at = datetime.now(UTC)
        if error:
            emitter.stage(s, "run.failed", {"error": error})
        else:
            emitter.stage(
                s, "run.completed", {"version_id": ctx.version_id, "number": ctx.version_number}
            )
        await s.commit()
    emitter.notify()


async def fail_orphaned_runs(sm: async_sessionmaker) -> int:
    """On startup, runs left queued/running by a previous process can never finish: fail them
    (and write the terminal event so SSE clients stop waiting)."""
    error = "The server restarted while this run was in progress"
    async with sm() as s:
        runs = (await s.scalars(select(Run).where(Run.status.in_(RUN_ACTIVE)))).all()
        for run in runs:
            last = await s.scalar(select(func.max(RunEvent.seq)).where(RunEvent.run_id == run.id))
            s.add(
                RunEvent(
                    run_id=run.id, seq=(last or 0) + 1, type="run.failed", payload={"error": error}
                )
            )
            run.status, run.error, run.finished_at = "failed", error, datetime.now(UTC)
        await s.commit()
        return len(runs)
