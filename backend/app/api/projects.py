import secrets
import string
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import active_run, get_owned_project, get_session, new_run
from app.models import Message, Project, Run, Version
from app.owner import get_owner_id
from app.schemas import (
    CreateProjectIn,
    MessageCreated,
    MessageIn,
    MessageOut,
    ProjectCreated,
    ProjectDetail,
    ProjectSummary,
    PublishOut,
    RunOut,
    VersionOut,
    VersionSummary,
)
from app.services.export import build_zip, slugify

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _title_from_prompt(prompt: str) -> str:
    first = prompt.strip().splitlines()[0]
    return first[:40] + ("…" if len(first) > 40 else "")


@router.post("", status_code=201, response_model=ProjectCreated)
async def create_project(
    body: CreateProjectIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    owner_id: str = Depends(get_owner_id),
):
    project = Project(owner_id=owner_id, title=_title_from_prompt(body.prompt))
    session.add(project)
    await session.flush()
    run = await new_run(
        session, request, project=project, kind="create", text=body.prompt, base_version_id=None
    )
    session.add(Message(project_id=project.id, run_id=run.id, role="user", content=body.prompt))
    await session.commit()
    request.app.state.executor.submit(run.id)
    return ProjectCreated(project=project, run=run)


@router.get("", response_model=list[ProjectSummary])
async def list_projects(
    session: AsyncSession = Depends(get_session), owner_id: str = Depends(get_owner_id)
):
    rows = await session.scalars(
        select(Project)
        .where(Project.owner_id == owner_id)
        .order_by(Project.updated_at.desc())
        .limit(50)
    )
    return rows.all()


@router.get("/{project_id}", response_model=ProjectDetail)
async def get_project(
    project: Project = Depends(get_owned_project), session: AsyncSession = Depends(get_session)
):
    messages = (
        await session.scalars(
            select(Message).where(Message.project_id == project.id).order_by(Message.id)
        )
    ).all()
    versions = (
        await session.scalars(
            select(Version).where(Version.project_id == project.id).order_by(Version.number.desc())
        )
    ).all()
    runs = (
        await session.scalars(
            select(Run).where(Run.project_id == project.id).order_by(Run.created_at)
        )
    ).all()
    current = next((v for v in versions if v.id == project.current_version_id), None)
    return ProjectDetail(
        project=project,
        messages=[MessageOut.model_validate(m) for m in messages],
        versions=[VersionSummary.model_validate(v) for v in versions],
        current_version=VersionOut.model_validate(current) if current else None,
        runs=[RunOut.model_validate(r) for r in runs],
        active_run=next(
            (RunOut.model_validate(r) for r in runs if r.status in ("queued", "running")), None
        ),
    )


@router.post("/{project_id}/messages", status_code=202, response_model=MessageCreated)
async def post_message(
    body: MessageIn,
    request: Request,
    project: Project = Depends(get_owned_project),
    session: AsyncSession = Depends(get_session),
):
    if project.current_version_id is None:
        # The first run is still in progress (or failed). Nothing to iterate on yet.
        raise HTTPException(409, "The app has not been generated yet")
    run = await new_run(
        session,
        request,
        project=project,
        kind="iterate",
        text=body.content,
        base_version_id=project.current_version_id,
    )
    message = Message(project_id=project.id, run_id=run.id, role="user", content=body.content)
    session.add(message)
    await session.commit()
    request.app.state.executor.submit(run.id)
    return MessageCreated(message=message, run=run)


@router.get("/{project_id}/versions/{version_id}", response_model=VersionOut)
async def get_version(
    version_id: str,
    project: Project = Depends(get_owned_project),
    session: AsyncSession = Depends(get_session),
):
    version = await session.get(Version, version_id)
    if version is None or version.project_id != project.id:
        raise HTTPException(404, "Version not found")
    return version


@router.post("/{project_id}/versions/{version_id}/restore", response_model=VersionSummary)
async def restore_version(
    version_id: str,
    project: Project = Depends(get_owned_project),
    session: AsyncSession = Depends(get_session),
):
    """Non-destructive rollback: copies an old version's files into a NEW latest version."""
    if await active_run(session, project.id):
        raise HTTPException(409, "A run is in progress for this project")
    source = await session.get(Version, version_id)
    if source is None or source.project_id != project.id:
        raise HTTPException(404, "Version not found")
    if source.id == project.current_version_id:
        return source

    number = (
        await session.scalar(
            select(func.max(Version.number)).where(Version.project_id == project.id)
        )
        or 0
    ) + 1
    restored = Version(
        project_id=project.id,
        number=number,
        files=dict(source.files),
        summary=f"Restored from v{source.number}",
        fix_attempts=source.fix_attempts,
    )
    session.add(restored)
    await session.flush()
    project.current_version_id = restored.id
    session.add(
        Message(
            project_id=project.id, role="system", content=f"Restored v{source.number} as v{number}"
        )
    )
    await session.commit()
    return restored


_SLUG_ALPHABET = string.ascii_lowercase + string.digits


@router.post("/{project_id}/publish", response_model=PublishOut)
async def publish(
    project: Project = Depends(get_owned_project), session: AsyncSession = Depends(get_session)
):
    """Publish (or re-publish) the CURRENT version at a stable public URL /p/<slug>."""
    if project.current_version_id is None:
        raise HTTPException(409, "还没有可发布的版本")
    if project.published_slug is None:
        for _ in range(5):
            slug = "".join(secrets.choice(_SLUG_ALPHABET) for _ in range(8))
            if not await session.scalar(select(Project.id).where(Project.published_slug == slug)):
                project.published_slug = slug
                break
        else:
            raise HTTPException(500, "无法生成发布地址，请重试")
    project.published_version_id = project.current_version_id
    version = await session.get(Version, project.current_version_id)
    await session.commit()
    return PublishOut(
        slug=project.published_slug, version_id=version.id, version_number=version.number
    )


@router.delete("/{project_id}/publish", status_code=204)
async def unpublish(
    project: Project = Depends(get_owned_project), session: AsyncSession = Depends(get_session)
):
    project.published_slug = None
    project.published_version_id = None
    await session.commit()


@router.get("/{project_id}/export")
async def export_project(
    request: Request,
    project: Project = Depends(get_owned_project),
    session: AsyncSession = Depends(get_session),
):
    """Download the current version as a runnable Vite project (zip)."""
    version = (
        await session.get(Version, project.current_version_id)
        if project.current_version_id
        else None
    )
    if version is None:
        raise HTTPException(409, "还没有可导出的版本")
    data = build_zip(
        title=project.title,
        version_number=version.number,
        files=version.files,
        dependencies=request.app.state.settings.dependency_whitelist,
    )
    ascii_name = f"{slugify(project.title)}-v{version.number}.zip"
    utf8_name = quote(f"{project.title}-v{version.number}.zip")
    return Response(
        data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}"
        },
    )
