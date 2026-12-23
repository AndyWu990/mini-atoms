import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import preview, projects, public, runs
from app.config import Settings, get_settings
from app.db import Base, make_engine, make_sessionmaker
from app.events import EventBus
from app.llm.base import LLMProvider
from app.llm.demo import DemoProvider
from app.llm.openai_provider import OpenAICompatProvider
from app.owner import OwnerMiddleware
from app.services.execution import ExecutionDeps, InProcessExecutor, fail_orphaned_runs
from app.services.preview import PreviewBuilder

logger = logging.getLogger("mini_atoms")


def build_llm(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "demo":
        return DemoProvider()
    return OpenAICompatProvider(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
        fallbacks=settings.llm_fallbacks,
        retry_delays=settings.llm_retry_delay_list,
        extra_body=settings.llm_extra_body_dict,
        parallel_tool_calls=settings.llm_parallel_tool_calls,
    )


def create_app(settings: Settings | None = None, llm: LLMProvider | None = None) -> FastAPI:
    settings = settings or get_settings()
    if not logging.getLogger().handlers:  # uvicorn only configures its own loggers
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = make_engine(settings.database_url)
        async with engine.begin() as conn:
            # Fine for this scope; adopt Alembic migrations before the first schema change in prod.
            await conn.run_sync(Base.metadata.create_all)
        sessionmaker = make_sessionmaker(engine)
        bus = EventBus()
        deps = ExecutionDeps(settings, sessionmaker, bus, llm or build_llm(settings))
        app.state.settings = settings
        app.state.engine = engine
        app.state.sessionmaker = sessionmaker
        app.state.bus = bus
        app.state.executor = InProcessExecutor(deps)
        app.state.preview = PreviewBuilder(
            settings.preview_dir,
            timeout=settings.preview_build_timeout_seconds,
            concurrency=settings.preview_concurrency,
        )
        if not app.state.preview.available:
            logger.warning(
                "server-side preview disabled: esbuild / node_modules / tailwind script missing"
            )

        orphaned = await fail_orphaned_runs(sessionmaker)
        if orphaned:
            logger.warning("marked %d orphaned runs as failed", orphaned)
        yield
        await app.state.executor.shutdown()
        await engine.dispose()

    app = FastAPI(title="Mini Atoms", lifespan=lifespan)
    app.add_middleware(OwnerMiddleware)

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    app.include_router(projects.router)
    app.include_router(runs.router)
    app.include_router(public.router)
    app.include_router(preview.router)

    _mount_frontend(app, settings)
    return app


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    """Serve the built SPA (single-container deployment). No-op when there is no build."""
    static = Path(settings.static_dir) if settings.static_dir else None
    if not static or not (static / "index.html").is_file():
        return

    if (static / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        candidate = (static / path).resolve()
        if path and candidate.is_file() and static.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(static / "index.html")


app = create_app()
