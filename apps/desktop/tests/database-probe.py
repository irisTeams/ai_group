"""Validate concurrent session updates in SQLite."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile

workspace = tempfile.TemporaryDirectory(prefix="ai-group-sqlite-test-")
os.environ["AI_GROUP_DESKTOP_DATA"] = workspace.name
os.environ["DEBUG"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "packages/engine"))

from fastapi import HTTPException
from sqlalchemy import select
from app.main import create_app
from app.core.database import AsyncSessionLocal, close_db, init_db
from app.models.orm import Session
from app.models.session_title import SessionTitleJob
from app.services.discussion.runs import claim_run
from app.services.discussion.run_requests import lock_session
from app.repositories.session_titles import mark_title_manual, save_generated_title


async def main():
    create_app()
    await init_db()
    try:
        async with AsyncSessionLocal() as db:
            db.add_all([Session(id="race", title="并发验证"), Session(id="title-race", title="新讨论")])
            await db.flush()
            db.add(SessionTitleJob(session_id="title-race", status="running"))
            await db.commit()

        async def start():
            async with AsyncSessionLocal() as db:
                try:
                    await claim_run(db, "race", "本地并发验证", "chat", {})
                    await asyncio.sleep(.08)
                    await db.commit()
                    return "accepted"
                except HTTPException as error:
                    await db.rollback()
                    return error.status_code
        assert sorted(await asyncio.gather(start(), start()), key=str) == [409, "accepted"]

        async def rename():
            async with AsyncSessionLocal() as db:
                session = await lock_session(db, "title-race")
                session.title = "手动标题"
                await mark_title_manual(db, session.id)
                await asyncio.sleep(.08)
                await db.commit()
        async def generate():
            await asyncio.sleep(.01)
            async with AsyncSessionLocal() as db:
                result = await save_generated_title(db, "title-race", "模型生成的标题")
                await db.commit()
                return result
        _, updated = await asyncio.gather(rename(), generate())
        assert not updated
        async with AsyncSessionLocal() as db:
            assert (await db.get(Session, "title-race")).title == "手动标题"

        # A blanket BEGIN IMMEDIATE would block this nested writer.
        async with AsyncSessionLocal() as reader:
            row = await reader.scalar(select(Session).where(Session.id == "race"))
            async with AsyncSessionLocal() as writer:
                writer.add(Session(id="event-writer", title="事件写入"))
                await asyncio.wait_for(writer.commit(), 3)
            row.preview = "读写可并行"
            await asyncio.wait_for(reader.commit(), 3)
        print("PASS: SQLite run acceptance, manual title precedence and nested event writes")
    finally:
        await close_db()
        workspace.cleanup()


asyncio.run(main())
