import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api.v1.router import api_v1_router
from app.core.cache import dispose_cache, get_cache
from app.core.config import get_settings
from app.core.database import Base, dispose_engine, get_engine, get_session_factory
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.modules.admin import models as _admin_models  # noqa: F401
from app.modules.admin.service import ensure_default_settings
from app.modules.ai import models as _ai_models  # noqa: F401
from app.modules.auth import models as _auth_models  # noqa: F401
from app.modules.auth.service import ensure_default_roles
from app.modules.categories import models as _cat_models  # noqa: F401
from app.modules.chat import models as _chat_models  # noqa: F401
from app.modules.chat.router import ws_router as chat_ws_router
from app.modules.embeddings import models as _emb_models  # noqa: F401
from app.modules.listings import models as _listing_models  # noqa: F401
from app.modules.locations import models as _loc_models  # noqa: F401
from app.modules.media import models as _media_models  # noqa: F401
from app.modules.notifications import models as _notif_models  # noqa: F401
from app.modules.promotions import models as _promotions_models  # noqa: F401
from app.modules.search import models as _search_models  # noqa: F401
from app.modules.stores import models as _stores_models  # noqa: F401
from app.modules.verticals import models as _vertical_models  # noqa: F401


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.app_env in ("development", "test"):
        async with get_engine().begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with get_session_factory()() as db:
            await ensure_default_roles(db)
            await ensure_default_settings(db)
    yield
    await dispose_cache()
    await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=f"{settings.app_name} Marketplace API",
        version="0.1.0",
        description="Modular Monolith REST API for Bangladesh's AI-Powered Classified Marketplace.",
        docs_url="/docs" if not settings.is_production else None,
        redoc_url="/redoc" if not settings.is_production else None,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_context_and_security_headers(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    register_exception_handlers(app)

    media_dir = Path(settings.media_local_dir)
    media_dir.mkdir(parents=True, exist_ok=True)
    app.mount(settings.media_public_base_url, StaticFiles(directory=str(media_dir)), name="media")

    app.include_router(api_v1_router, prefix=settings.api_v1_prefix)
    app.include_router(chat_ws_router)

    @app.get("/health", tags=["Health"])
    async def health() -> dict:
        return {"status": "ok", "service": settings.app_name, "env": settings.app_env}

    @app.get("/ready", tags=["Health"])
    async def ready() -> dict:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
        cache = get_cache()
        cache_ok = await cache.ping()
        return {
            "status": "ready",
            "database": "ok",
            "cache_backend": cache.name,
            "cache_ok": cache_ok,
            "search_engine": settings.search_engine,
        }

    return app


app = create_app()
