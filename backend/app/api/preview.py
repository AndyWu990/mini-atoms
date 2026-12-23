"""Serves the server-built fallback preview (see services/preview.py).

SECURITY: the HTML runs LLM-written code. It must never run with our origin's cookies, otherwise a
crafted prompt could make the generated app call our API as whoever is looking at it. So every
response carries `Content-Security-Policy: sandbox ...` WITHOUT `allow-same-origin`: the browser
gives the document a unique opaque origin even if somebody opens the URL directly, and the
frontend also puts it in an <iframe sandbox="allow-scripts ..."> (defence in depth).
Consequence: no cookies on sub-requests, hence everything is inlined into one document.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_session
from app.models import Project, Version
from app.owner import get_owner_id

router = APIRouter(prefix="/api", tags=["preview"])

SANDBOX_HEADERS = {
    "Content-Security-Policy": "sandbox allow-scripts allow-forms allow-modals allow-popups",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


async def _html_response(request: Request, files: dict[str, str], cache: str) -> Response:
    builder = request.app.state.preview
    if not builder.available:
        raise HTTPException(503, "服务端预览在当前部署里不可用")
    result = await builder.build(files)
    headers = {**SANDBOX_HEADERS, "Cache-Control": cache, "Vary": "Accept-Encoding"}
    if "gzip" in request.headers.get("accept-encoding", ""):
        headers["Content-Encoding"] = "gzip"
        return Response(result.html_gzip, media_type="text/html; charset=utf-8", headers=headers)
    return Response(result.html, media_type="text/html; charset=utf-8", headers=headers)


@router.get("/preview/{version_id}")
async def preview_version(
    version_id: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
    owner_id: str = Depends(get_owner_id),
):
    """The owner can preview any of their versions; anyone can preview a version that is published."""
    version = await session.get(Version, version_id)
    project = await session.get(Project, version.project_id) if version else None
    published = bool(
        project and project.published_slug and project.published_version_id == version_id
    )
    if project is None or not (project.owner_id == owner_id or published):
        raise HTTPException(404, "Version not found")
    return await _html_response(request, version.files, "private, max-age=300")


@router.get("/p/{slug}/preview")
async def preview_published(
    slug: str, request: Request, session: AsyncSession = Depends(get_session)
):
    project = await session.scalar(select(Project).where(Project.published_slug == slug))
    version = await session.get(Version, project.published_version_id) if project else None
    if version is None:
        raise HTTPException(404, "页面不存在或已取消发布")
    return await _html_response(request, version.files, "public, max-age=300")


@router.get("/preview-assets/tailwind.js")
async def tailwind_script(request: Request):
    """Tailwind's Play script, vendored in the repo so the preview needs no external CDN."""
    builder = request.app.state.preview
    if not builder.available:
        raise HTTPException(503, "服务端预览在当前部署里不可用")
    return Response(
        builder.tailwind_script(),
        media_type="text/javascript; charset=utf-8",
        headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff"},
    )
