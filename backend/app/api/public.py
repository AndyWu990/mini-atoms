from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_session
from app.models import Project, Version
from app.schemas import PublicApp

router = APIRouter(prefix="/api/p", tags=["public"])


@router.get("/{slug}", response_model=PublicApp)
async def get_published(slug: str, session: AsyncSession = Depends(get_session)):
    """Public, read-only, no cookie needed. Serves the snapshot pinned at publish time."""
    project = await session.scalar(select(Project).where(Project.published_slug == slug))
    version = await session.get(Version, project.published_version_id) if project else None
    if project is None or version is None:
        raise HTTPException(404, "页面不存在或已取消发布")
    return PublicApp(
        slug=slug,
        title=project.title,
        version_number=version.number,
        summary=version.summary,
        files=version.files,
        published_at=project.updated_at,
    )
