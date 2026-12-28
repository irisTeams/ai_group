"""Share disposable MySQL schemas with opt-in integration tests."""
from contextlib import asynccontextmanager
import os
import re
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine


@asynccontextmanager
async def isolated_mysql():
    from app.config import settings

    url = make_url(settings.DATABASE_URL)
    if os.environ.get("RUN_MYSQL_CONCURRENCY") != "1" or url.get_backend_name() != "mysql":
        raise RuntimeError("Requires opt-in MySQL tests")
    name = "ai_group_test_" + uuid4().hex
    admin = create_async_engine(url._replace(database=None), hide_parameters=True)
    try:
        async with admin.begin() as db:
            await db.execute(text(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4"))
        engine = create_async_engine(url.set(database=name), hide_parameters=True)
        try:
            yield engine
        finally:
            await engine.dispose()
            if not re.fullmatch(r"ai_group_test_[0-9a-f]{32}", name) or engine.url.database != name:
                raise RuntimeError("Invalid disposable schema")
            async with admin.begin() as db:
                await db.execute(text(f"DROP DATABASE `{name}`"))
    finally:
        await admin.dispose()
