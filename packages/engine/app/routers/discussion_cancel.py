"""
讨论取消 API 路由

允许前端取消正在运行的后台讨论任务。
"""
import logging
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel
from uuid import UUID

from app.core.database import get_db
from app.services.discussion.debate_service import DiscussionService
from app.services.discussion.chat_runtime import ChatRuntime
from app.models.research import ResearchRun
from app.services.discussion.run_requests import lock_session
from app.services.discussion.runs import ACTIVE_STATUSES
from app.models.orm import SessionMessage
from app.models.session_title import SessionTitleJob
from app.services.sessions.titles import SessionTitleTasks

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/discussion", tags=["discussion"])


class CancelRequest(BaseModel):
    run_id: UUID | None = None


@router.post("/cancel/{session_id}")
async def cancel_discussion(session_id: str, req: CancelRequest | None = None, db: AsyncSession = Depends(get_db)):
    """取消正在进行的讨论"""
    await lock_session(db, session_id)
    run = await db.scalar(select(ResearchRun).where(ResearchRun.session_id == session_id)
                          .order_by(ResearchRun.round.desc()).limit(1).with_for_update())
    if not run:
        return {"message": "该会话没有正在进行的讨论"}
    if req and req.run_id and str(req.run_id) != run.id:
        raise HTTPException(status_code=409, detail="此轮已结束，新的讨论不会被停止")
    active = run.status in ACTIVE_STATUSES
    if active:
        run.status = "cancelling"
    # Persist this before signalling tasks, so a not-yet-started title job
    # cannot launch after stop or overwrite the title with a late response.
    job = await db.get(SessionTitleJob, session_id)
    if job and job.status in ('pending', 'running'):
        source = await db.get(SessionMessage, job.question_id) if job.question_id else None
        if source and source.round == run.round:
            job.status = 'cancelled'
    await db.commit()
    if active and run.mode == "single":
        ChatRuntime.cancel(session_id, run.id)
    elif active:
        DiscussionService.cancel_session(session_id, run.id)
    await SessionTitleTasks.cancel(session_id, run.id)
    # Keep ownership until every model/search worker has saved its partial result.
    return {"message": "取消请求已发送"}
