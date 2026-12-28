"""Replace only the last user turn, retaining old records for provenance and usage."""
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import load_only

from app.models.orm import Session, SessionMessage
from app.models.research import ResearchRun
from app.models.session_title import SessionTitleJob
from app.models.memory import MemoryItem, RecordVersion


def visible_message():
    return SessionMessage.metadata_["superseded"].as_boolean().is_not(True)


def visible_run():
    return ResearchRun.options["superseded"].as_boolean().is_not(True)


@dataclass(frozen=True, slots=True)
class EditSource:
    session: Session
    message: SessionMessage
    run: ResearchRun

    @property
    def attachment_ids(self) -> list[str]:
        return [item["id"] for item in (self.message.metadata_ or {}).get("attachments", [])]


async def edit_source(db, session: Session, message_id: str) -> EditSource:
    """Read the original settings while holding the session lock, including on retries."""
    row = (await db.execute(
        select(SessionMessage, ResearchRun).outerjoin(ResearchRun,
            (ResearchRun.session_id == SessionMessage.session_id) & (ResearchRun.round == SessionMessage.round))
        .where(SessionMessage.id == message_id, SessionMessage.session_id == session.id, SessionMessage.type == "user")
        .options(load_only(SessionMessage.id, SessionMessage.round, SessionMessage.metadata_),
                 load_only(ResearchRun.id, ResearchRun.mode, ResearchRun.options, ResearchRun.status))
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "用户消息不存在")
    message, run = row
    if not run:
        raise HTTPException(409, "这条旧消息缺少运行设置，请复制内容后重新发送")
    return EditSource(session, message, run)


async def replacement_attachments(db, source: EditSource | None, attachment_ids: list[str]):
    from app.repositories.attachments import resolve
    if source is None:
        return await resolve(db, attachment_ids, unbound=True)
    # A retry may refer to an already replaced message. Check freshness only after receipt lookup.
    last = await db.scalar(select(SessionMessage.id).where(
        SessionMessage.session_id == source.session.id, SessionMessage.type == "user", visible_message())
        .order_by(SessionMessage.round.desc(), SessionMessage.created_at.desc()).limit(1))
    if last != source.message.id:
        raise HTTPException(409, "只能编辑最后一条用户消息，请刷新会话")
    if source.run.status in ('queued', 'running', 'cancelling'):
        raise HTTPException(409, "请先停止或等待本轮完成后编辑")
    if set(source.attachment_ids) != set(attachment_ids):
        raise HTTPException(409, "重新发送时需保留原消息附件，请刷新后重试")
    return await resolve(db, attachment_ids, unbound=True, allowed_message_id=source.message.id)


async def supersede_turn(db, source: EditSource | None):
    if source is None:
        return
    session_id, message_id = source.session.id, source.message.id
    rows = (await db.scalars(select(SessionMessage).where(
        SessionMessage.session_id == session_id, SessionMessage.round == source.message.round,
        SessionMessage.id != message_id).options(load_only(SessionMessage.metadata_)))).all()
    for row in [source.message, *rows]:
        row.metadata_ = {**(row.metadata_ or {}), 'superseded': True}
    source.run.options = {**source.run.options, 'superseded': True}
    job = await db.get(SessionTitleJob, session_id)
    if job and job.question_id == message_id and job.status in ('pending', 'running'):
        job.status = 'failed'

    # Retract only untouched automatic facts derived from this user message.
    # User-authored decisions and manually revised memories remain unchanged.
    from app.repositories.memory import lock_scope, versioned_update, append_version, memory_public
    candidates = (await db.scalars(select(MemoryItem).where(
        MemoryItem.status.in_(('confirmed', 'candidate'))))).all()
    candidates = [item for item in candidates if any(source.get('message_id') == message_id
        and source.get('capture') == 'automatic' for source in item.sources)]
    for scope in sorted({item.scope_key for item in candidates}):
        await lock_scope(db, scope)
    for item in candidates:
        await db.refresh(item)
        if item.status not in ('confirmed', 'candidate') or not any(
            source.get('message_id') == message_id and source.get('capture') == 'automatic' for source in item.sources):
            continue
        version = await db.scalar(select(RecordVersion).where(RecordVersion.entity_type == 'memory',
            RecordVersion.entity_id == item.id, RecordVersion.version == item.version))
        if not version or version.reason != '自动提取并记录':
            continue
        await versioned_update(db, MemoryItem, item, {'status': 'archived', 'active_topic': None}, item.version)
        await append_version(db, 'memory', item, memory_public, '来源消息已编辑，撤回旧的自动记录')
    await db.flush()
