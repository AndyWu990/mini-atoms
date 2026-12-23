import asyncio

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import active_run, get_session, new_run
from app.events import TERMINAL_EVENTS, format_sse
from app.models import Message, Project, Run, RunEvent, Version
from app.owner import get_owner_id
from app.schemas import FixOut, RunOut, RuntimeErrorsIn

router = APIRouter(prefix="/api/runs", tags=["runs"])

HEARTBEAT_SECONDS = 15
BATCH = 200


async def _get_owned_run(run_id: str, session: AsyncSession, owner_id: str) -> Run:
    run = await session.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    project = await session.get(Project, run.project_id)
    if project is None or project.owner_id != owner_id:
        raise HTTPException(404, "Run not found")
    return run


@router.get("/{run_id}", response_model=RunOut)
async def get_run(
    run_id: str,
    session: AsyncSession = Depends(get_session),
    owner_id: str = Depends(get_owner_id),
):
    return await _get_owned_run(run_id, session, owner_id)


@router.get("/{run_id}/events")
async def stream_events(
    run_id: str,
    request: Request,
    after: int = 0,
    last_event_id: str | None = Header(default=None),
    session: AsyncSession = Depends(get_session),
    owner_id: str = Depends(get_owner_id),
):
    """SSE: replay stored events with seq > `after`, then tail new ones until the run ends.

    `after` can also come from the standard `Last-Event-ID` header (sent by EventSource when it
    reconnects), so a refreshed or reconnecting client never loses or duplicates progress.
    """
    await _get_owned_run(run_id, session, owner_id)
    await session.close()  # don't hold a pooled connection for the whole stream

    cursor = after
    if cursor == 0 and last_event_id and last_event_id.isdigit():
        cursor = int(last_event_id)

    bus = request.app.state.bus
    sessionmaker = request.app.state.sessionmaker

    async def generate():
        nonlocal cursor
        yield "retry: 2000\n\n"
        while True:
            # Subscribe BEFORE reading so a notify between read and wait is not lost.
            wakeup = bus.subscribe(run_id)
            try:
                async with sessionmaker() as s:
                    # Read status BEFORE events: the terminal status and terminal event commit
                    # together, so seeing a terminal status guarantees the event is readable.
                    status = await s.scalar(select(Run.status).where(Run.id == run_id))
                    events = (
                        await s.scalars(
                            select(RunEvent)
                            .where(RunEvent.run_id == run_id, RunEvent.seq > cursor)
                            .order_by(RunEvent.seq)
                            .limit(BATCH)
                        )
                    ).all()
                for ev in events:
                    cursor = ev.seq
                    yield format_sse(ev.seq, ev.type, ev.payload)
                    if ev.type in TERMINAL_EVENTS:
                        return
                if len(events) == BATCH:
                    continue
                if status not in ("queued", "running"):
                    return  # finished and fully drained (e.g. reconnect after the end)
                try:
                    await asyncio.wait_for(wakeup.wait(), HEARTBEAT_SECONDS)
                except TimeoutError:
                    yield ": ping\n\n"
                if await request.is_disconnected():
                    return
            finally:
                bus.unsubscribe(run_id, wakeup)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


def _format_errors(body: RuntimeErrorsIn) -> str:
    lines = []
    for e in body.errors:
        loc = ""
        if e.file:
            loc = (
                f" ({e.file}"
                + (f":{e.line}" if e.line else "")
                + (f":{e.column}" if e.column else "")
                + ")"
            )
        lines.append(f"- {e.message}{loc}")
    return "\n".join(lines)


@router.post("/{run_id}/runtime-errors", response_model=FixOut)
async def report_runtime_errors(
    run_id: str,
    body: RuntimeErrorsIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    owner_id: str = Depends(get_owner_id),
):
    """The preview reports compile/runtime errors of the version produced by `run_id`.

    Starts a `fix` run unless: a run is active, the version is no longer current, or the version
    lineage already used its automatic fixes (settings.max_auto_fixes_per_version).
    """
    run = await _get_owned_run(run_id, session, owner_id)
    project = await session.get(Project, run.project_id)

    def skip(reason: str) -> FixOut:
        return FixOut(triggered=False, reason=reason)

    version = await session.scalar(select(Version).where(Version.run_id == run.id))
    if version is None:
        return skip("run_produced_no_version")
    if project.current_version_id != version.id:
        return skip("stale_version")
    if await active_run(session, project.id):
        return skip("run_in_progress")

    spent = version.fix_attempts + (
        await session.scalar(
            select(func.count())
            .select_from(Run)
            .where(Run.kind == "fix", Run.base_version_id == version.id)
        )
        or 0
    )
    if spent >= request.app.state.settings.max_auto_fixes_per_version:
        return skip("limit_reached")

    text = _format_errors(body)
    fix = await new_run(
        session, request, project=project, kind="fix", text=text, base_version_id=version.id
    )
    session.add(
        Message(
            project_id=project.id,
            run_id=fix.id,
            role="system",
            content=f"Auto-fix: the preview reported errors on v{version.number}:\n{text}"[:4000],
        )
    )
    await session.commit()
    request.app.state.executor.submit(fix.id)
    return FixOut(triggered=True, run=RunOut.model_validate(fix))


@router.post("/{run_id}/retry", status_code=202, response_model=RunOut)
async def retry_run(
    run_id: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
    owner_id: str = Depends(get_owner_id),
):
    """Re-run the most recent failed run with the same request (same project, same base version).

    Not offered for `fix` runs: that would sidestep the cap on automatic fixes per version.
    """
    run = await _get_owned_run(run_id, session, owner_id)
    project = await session.get(Project, run.project_id)
    if run.status != "failed":
        raise HTTPException(409, "只有失败的运行可以重试")
    if run.kind == "fix":
        raise HTTPException(409, "自动修复失败后不能重试")
    latest = await session.scalar(
        select(Run).where(Run.project_id == project.id).order_by(Run.created_at.desc()).limit(1)
    )
    if latest.id != run.id:
        raise HTTPException(409, "只能重试最近一次运行")
    if run.kind == "iterate" and project.current_version_id != run.base_version_id:
        raise HTTPException(409, "应用版本已经变化，请重新提出修改")

    new = await new_run(
        session,
        request,
        project=project,
        kind=run.kind,
        text=run.request,
        base_version_id=run.base_version_id,
        is_retry=True,
    )
    session.add(Message(project_id=project.id, run_id=new.id, role="system", content="Retry"))
    await session.commit()
    request.app.state.executor.submit(new.id)
    return RunOut.model_validate(new)
