"""
仓库模块 - 会话 CRUD
"""
import json
from typing import Optional

from sqlalchemy import and_, or_, select, delete, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import Session, SessionMessage, SessionModelLink
from app.models.memory import ProjectSession
from app.models.research import ResearchRun
from app.models.session_title import SessionTitleJob
from app.repositories.message_edits import visible_message, visible_run


# ── Session ──

async def has_active_discussion(db: AsyncSession) -> bool:
    # Both chat modes set this in the acceptance transaction and clear it only
    # after finalization, including when a stop request is still being processed.
    stmt = select(Session.id).where(Session.is_discussing.is_(True)).limit(1)
    return await db.scalar(stmt) is not None


async def list_sessions(db: AsyncSession):
    # Read the title and its asynchronous job in the same snapshot. Avoid
    # materializing model selections or an unbounded IN list of session IDs.
    stmt = (select(Session.id, Session.title, Session.preview, Session.phase, Session.message_count,
                   Session.is_discussing, Session.created_at, Session.updated_at, ProjectSession.project_id,
                   func.coalesce(SessionTitleJob.status, "idle").label("title_status"))
            .outerjoin(ProjectSession, ProjectSession.session_id == Session.id)
            .outerjoin(SessionTitleJob, SessionTitleJob.session_id == Session.id)
            .order_by(Session.updated_at.desc(), Session.created_at.desc(), Session.id))
    return (await db.execute(stmt)).all()


async def get_session(db: AsyncSession, session_id: str) -> Optional[Session]:
    stmt = select(Session).where(Session.id == session_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def create_session(db: AsyncSession, data: dict) -> Session:
    session = Session(**data)
    db.add(session)
    await db.flush()
    return session


async def update_session(db: AsyncSession, session_id: str, data: dict) -> Optional[Session]:
    session = await get_session(db, session_id)
    if not session:
        return None
    for k, v in data.items():
        if v is not None:
            setattr(session, k, v)
    await db.flush()
    return session


async def delete_session(db: AsyncSession, session_id: str) -> bool:
    stmt = delete(Session).where(Session.id == session_id)
    result = await db.execute(stmt)
    await db.flush()
    return result.rowcount > 0


# ── SessionMessage ──

async def round_window(db: AsyncSession, session_id: str, limit: int,
                       before: int | None = None) -> tuple[list[int], int]:
    """Page on visible round keys. Edited turns leave gaps in the physical numbers."""
    conditions = [SessionMessage.session_id == session_id, visible_message()]
    if before is not None:
        conditions.append(SessionMessage.round < before)
    statement = (select(SessionMessage.round).where(*conditions).distinct()
                 .order_by(SessionMessage.round.desc()).limit(limit + 1))
    rounds = list(await db.scalars(statement))
    if len(rounds) <= limit:
        return rounds, 0
    rounds = rounds[:limit]
    remaining = await db.scalar(select(func.count(SessionMessage.round.distinct())).where(
        *conditions, SessionMessage.round < rounds[-1]))
    return rounds, remaining or 0


async def list_messages(db: AsyncSession, session_id: str, *, rounds: list[int] | None = None) -> list[SessionMessage]:
    stmt = (select(SessionMessage)
            .where(SessionMessage.session_id == session_id, visible_message())
            .order_by(SessionMessage.round, SessionMessage.created_at))
    if rounds is not None:
        stmt = stmt.where(SessionMessage.round.in_(rounds))
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def context_messages(db: AsyncSession, session_id: str, before_round: int):
    """Project the prior turn index, including manifests for older file references."""
    if before_round <= 1:
        return []
    stmt = (select(SessionMessage.id, SessionMessage.type, SessionMessage.model_id, SessionMessage.round,
                   SessionMessage.phase, func.char_length(SessionMessage.content).label("characters"),
                   SessionMessage.metadata_["status"].as_string().label("status"),
                   SessionMessage.metadata_["attachments"].label("attachments"))
            .outerjoin(ResearchRun, and_(ResearchRun.session_id == SessionMessage.session_id,
                                         ResearchRun.round == SessionMessage.round))
            .where(SessionMessage.session_id == session_id, SessionMessage.round < before_round, visible_message(),
                   # A cancelled run can have a perfectly complete proposal and a user
                   # message with no individual status. Keep pre-run legacy rows.
                   or_(ResearchRun.id.is_(None), and_(ResearchRun.status.in_(("done", "partial")), visible_run())))
            .order_by(SessionMessage.round, SessionMessage.created_at, SessionMessage.id))
    return (await db.execute(stmt)).all()


async def context_message_signals(db: AsyncSession, session_id: str, message_ids: list[str],
                                  signals: tuple[tuple[str, ...], ...]) -> dict[str, tuple[bool, ...]]:
    """For oversized archives rank candidates in SQL without transferring every body."""
    matches = [or_(*(SessionMessage.content.contains(term, autoescape=True) for term in group))
               for group in signals]
    result = {}
    for start in range(0, len(message_ids), 400):
        stmt = select(SessionMessage.id, *matches).where(
            SessionMessage.session_id == session_id, SessionMessage.id.in_(message_ids[start:start + 400]),
            visible_message())
        result.update({key: tuple(values) for key, *values in await db.execute(stmt)})
    return result


async def context_message_text(db: AsyncSession, session_id: str, message_ids: list[str]) -> dict[str, str]:
    stmt = select(SessionMessage.id, SessionMessage.content).where(
        SessionMessage.session_id == session_id, SessionMessage.id.in_(message_ids), visible_message())
    return dict((await db.execute(stmt)).all())


async def next_round_number(db: AsyncSession, session_id: str) -> int:
    stmt = (select(func.coalesce(func.max(SessionMessage.round), 0))
            .where(SessionMessage.session_id == session_id))
    result = await db.execute(stmt)
    return (result.scalar() or 0) + 1


async def create_message(db: AsyncSession, data: dict) -> SessionMessage:
    msg = SessionMessage(**data)
    db.add(msg)
    await db.flush()
    return msg


async def count_messages(db: AsyncSession, session_id: str) -> int:
    stmt = (select(func.count())
            .select_from(SessionMessage)
            .where(SessionMessage.session_id == session_id, visible_message()))
    result = await db.execute(stmt)
    return result.scalar() or 0


# ── SessionModelLink ──

async def set_session_models(db: AsyncSession, session_id: str, model_ids: list[str], chief_id: Optional[str] = None):
    """设置会话的参与模型"""
    # 清空旧关联
    stmt = delete(SessionModelLink).where(SessionModelLink.session_id == session_id)
    await db.execute(stmt)

    # 创建新关联
    for mid in model_ids:
        role = "chief_judge" if mid == chief_id else "discussant"
        link = SessionModelLink(session_id=session_id, model_id=mid, role=role)
        db.add(link)

    # 更新 session 的 model_ids JSON 字段
    session = await get_session(db, session_id)
    if session:
        session.model_ids = model_ids
        session.chief_judge_id = chief_id

    await db.flush()


async def get_session_models(db: AsyncSession, session_id: str) -> list[SessionModelLink]:
    stmt = (select(SessionModelLink)
            .where(SessionModelLink.session_id == session_id))
    result = await db.execute(stmt)
    return list(result.scalars().all())
