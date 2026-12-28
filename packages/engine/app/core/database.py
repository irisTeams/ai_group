"""Transactional storage for shared and local workspaces."""
import os

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import event
from app.config import settings
from app.core.workspace import NewerWorkspaceError, PROTECTED_VERSION, WORKSPACE_VERSION
from app.core.workspace_keys import clean_old_pages, upgrade_keys


_sqlite = settings.DATABASE_URL.startswith("sqlite+")
engine = create_async_engine(settings.DATABASE_URL, echo=settings.DEBUG, hide_parameters=True,
    **({"connect_args": {"timeout": 30}, "pool_size": 5, "max_overflow": 0} if _sqlite else {
        "pool_size": settings.DB_POOL_SIZE, "max_overflow": settings.DB_MAX_OVERFLOW,
        "pool_recycle": 3600,
    }))

if _sqlite:
    @event.listens_for(engine.sync_engine, "connect")
    def sqlite_connection(connection, _):
        cursor = connection.cursor()
        try:
            # Switching to WAL writes the database header. A newer workspace
            # must be rejected before the first persistent change.
            cursor.execute("PRAGMA user_version")
            if not 0 <= cursor.fetchone()[0] <= WORKSPACE_VERSION:
                raise NewerWorkspaceError("This workspace requires a newer desktop version")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=30000")
        finally:
            cursor.close()

    @event.listens_for(engine.sync_engine, "before_execute")
    def sqlite_locking_read(connection, clause, multiparams, params, options):
        # SQLite omits FOR UPDATE. Reserve the writer before that locking read.
        # Ordinary reads keep the driver's legacy autocommit behavior, so an API
        # waiting for a model does not block UI reads or nested event writes.
        if getattr(clause, "_for_update_arg", None) is not None:
            if not connection.connection.driver_connection.in_transaction:
                connection.exec_driver_sql("BEGIN IMMEDIATE")

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """ORM 基类"""
    pass


async def get_db() -> AsyncSession:
    """获取数据库会话（用于 FastAPI 依赖注入）"""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def init_db():
    """初始化数据库（创建所有表）"""
    cleanup = False
    async with engine.begin() as conn:
        if _sqlite:
            # The SQLite driver's default transaction mode otherwise commits DDL independently.
            await conn.exec_driver_sql("BEGIN IMMEDIATE")
            version = (await conn.exec_driver_sql("PRAGMA user_version")).scalar_one()
            existing = version != 0 or bool((await conn.exec_driver_sql(
                "SELECT 1 FROM sqlite_schema WHERE type = 'table' LIMIT 1"
            )).scalar())
        await conn.run_sync(Base.metadata.create_all)
        from app.core.memory_schema import upgrade_memory_policy
        await upgrade_memory_policy(conn)
        from app.core.attachment_schema import upgrade_attachment_reading
        await upgrade_attachment_reading(conn)
        if _sqlite and WORKSPACE_VERSION == PROTECTED_VERSION:
            cleanup = await upgrade_keys(conn, version, existing=existing)
        if _sqlite and version != WORKSPACE_VERSION:
            await conn.exec_driver_sql(f"PRAGMA user_version={WORKSPACE_VERSION}")
    if cleanup:
        if os.environ.get("AI_GROUP_DESKTOP_TOKEN"):
            print("AI_GROUP_UPGRADING", flush=True)
        async with engine.begin() as conn:
            await clean_old_pages(conn)


async def close_db():
    """关闭数据库连接"""
    await engine.dispose()
