from collections.abc import AsyncIterator

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Project, Run
from app.owner import get_owner_id
from app.services.limits import enforce_limits


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


def client_ip(request: Request) -> str:
    """Client address as seen by our own reverse proxy.

    X-Forwarded-For is client-controlled on the left; each trusted proxy appends on the right.
    So with N trusted hops the real client is the Nth entry from the right.
    """
    hops = request.app.state.settings.trusted_proxy_hops
    forwarded = request.headers.get("x-forwarded-for")
    if hops > 0 and forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[max(len(parts) - hops, 0)]
    return request.client.host if request.client else ""


async def get_owned_project(
    project_id: str,
    session: AsyncSession = Depends(get_session),
    owner_id: str = Depends(get_owner_id),
) -> Project:
    project = await session.get(Project, project_id)
    if project is None or project.owner_id != owner_id:
        raise HTTPException(404, "Project not found")
    return project


async def new_run(
    session: AsyncSession,
    request: Request,
    *,
    project: Project,
    kind: str,
    text: str,
    base_version_id: str | None,
    is_retry: bool = False,
) -> Run:
    """Create a queued run. The partial unique index guarantees one active run per project."""
    ip = client_ip(request)
    await enforce_limits(
        session,
        settings=request.app.state.settings,
        kind=kind,
        owner_id=request.state.owner_id,
        ip=ip,
        is_retry=is_retry,
    )
    run = Run(
        project_id=project.id,
        kind=kind,
        request=text,
        base_version_id=base_version_id,
        owner_id=request.state.owner_id,
        client_ip=ip,
    )
    session.add(run)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(409, "A run is already in progress for this project") from None
    return run


async def active_run(session: AsyncSession, project_id: str) -> Run | None:
    return await session.scalar(
        select(Run).where(Run.project_id == project_id, Run.status.in_(("queued", "running")))
    )
