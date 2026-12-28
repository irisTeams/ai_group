"""
FastAPI 主入口

初始化应用、注册路由、数据库连接。
"""
from contextlib import asynccontextmanager
import asyncio
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.core.database import init_db, close_db, get_db
from app.routers import (
    attachments,
    budgets,
    knowledge_bases,
    documents,
    search,
    chunking_api,
    sessions,
    message_edits,
    model_configs,
    discussion,
    discussion_cancel,
    single_chat,
    embedding_configs,
    rerank_configs,
    web_search,
    projects,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期"""
    print(f"Starting {settings.APP_NAME} v{settings.APP_VERSION}")
    from app.services.parser.runtime import warm_file_parsers
    from app.core.http_client import client_options
    warm_file_parsers()
    # Initialize trust roots off the event loop, concurrently with database startup.
    # An invalid custom CA must not prevent access to existing local conversations.
    warm_tls = asyncio.create_task(asyncio.to_thread(client_options))
    # 初始化数据库
    try:
        await init_db()
        from app.core.database import AsyncSessionLocal
        from app.services.discussion.runs import recover_interrupted_runs
        from app.services.documents.ingestion import recover_document_jobs
        from app.repositories.session_titles import recover_title_jobs
        async with AsyncSessionLocal() as db:
            await recover_interrupted_runs(db)
            await recover_document_jobs(db)
            await recover_title_jobs(db)
        print("Database ready; interrupted work recovered")
    except Exception as e:
        await asyncio.gather(warm_tls, return_exceptions=True)
        await close_db()
        raise RuntimeError(f"Database initialization failed ({type(e).__name__}); check configuration and migrations") from None

    try:
        yield
    finally:
        await asyncio.gather(warm_tls, return_exceptions=True)
        from app.services.discussion.finalization import RunFinalizer
        from app.services.sessions.titles import SessionTitleTasks
        await SessionTitleTasks.shutdown()
        await RunFinalizer.shutdown()
        await close_db()
        print("Application shutdown complete")


def create_app() -> FastAPI:
    """创建并配置 FastAPI 应用"""
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="AI Group 多模型讨论与决策建议",
        lifespan=lifespan,
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        # Validation failures may contain the entire connection request, including the key.
        route = getattr(request.scope.get("route"), "path", "")
        if route.startswith(("/api/models/", "/api/embedding/", "/api/rerank/")):
            detail = "请检查模型配置"
            if any("api_key" in item["loc"] for item in error.errors()):
                detail = "请检查 API 密钥格式"
            return JSONResponse({"detail": detail}, status_code=422)
        return await request_validation_exception_handler(request, error)

    # Local workspace only; LAN origins are not implicitly trusted.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://localhost:5174",
            "http://localhost:3000",
        ],
        allow_origin_regex=r"^http://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["ETag"],
    )

    app.include_router(attachments.router)
    app.include_router(budgets.router)

    # 注册路由
    app.include_router(knowledge_bases.router)   # /api/knowledge/*
    app.include_router(documents.router)          # /api/documents/*
    app.include_router(search.router)             # /api/search/*
    app.include_router(chunking_api.router)       # /api/chunk/*
    app.include_router(sessions.router)           # /api/sessions/*
    app.include_router(message_edits.router)
    app.include_router(model_configs.router)      # /api/models/*
    app.include_router(discussion.router)          # /api/discussion/*
    app.include_router(discussion_cancel.router)   # /api/discussion/cancel/*
    app.include_router(single_chat.router)         # /api/chat/*
    app.include_router(embedding_configs.router)     # /api/embedding/*
    app.include_router(rerank_configs.router)        # /api/rerank/*
    app.include_router(web_search.router)            # /api/research/*
    app.include_router(projects.router)              # /api/projects, /api/memory

    # 健康检查
    @app.get("/health")
    async def health_check(db: AsyncSession = Depends(get_db)):
        try:
            await asyncio.wait_for(db.scalar(select(1)), timeout=3)
        except Exception:
            raise HTTPException(status_code=503, detail="数据库暂不可用") from None
        return {
            "status": "ok",
            "app": settings.APP_NAME,
            "version": settings.APP_VERSION,
            "database": "ready",
            "schema": "022",
        }

    return app
