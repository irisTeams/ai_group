"""Database-serialized run ownership and crash recovery for the local workspace."""
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func, select, update

from app.models.orm import Session, SessionMessage
from app.models.research import ResearchRun, RunEvent, SearchTrace
from app.repositories.sessions import next_round_number
from app.services.projects.context import build_context_snapshot, persist_context_evidence
from app.services.discussion.run_requests import lock_session, require_idle
from app.models.run_budget import RunUsage
from app.services.discussion.prompts import PROMPT_VERSION
from app.services.discussion.review_plan import REVIEW_SCHEDULE
from app.services.discussion.claims import DISCUSSION_PROTOCOL_VERSION
from app.services.discussion.model_response import MODEL_RESPONSE_PROTOCOL_VERSION

ACTIVE_STATUSES = ("queued", "running", "cancelling")
TERMINAL_STATUSES = ("done", "partial", "failed", "cancelled", "interrupted")


async def claim_run(db, session_id: str, question: str, mode: str, options: dict) -> tuple[Session, ResearchRun]:
    session = await lock_session(db, session_id)
    require_idle(session)
    return session, await create_run(db, session, question, mode, options)


async def create_run(db, session: Session, question: str, mode: str, options: dict) -> ResearchRun:
    """Create a run in the transaction that locked the session and checked its receipt."""
    session_id = session.id
    # The worker retrieves the shared evidence once, after releasing the acceptance lock.
    snapshot = await build_context_snapshot(db, session_id, question, options, defer_documents=True)
    if options.get("task_intent") == "planning":
        if not snapshot.get("project"):
            raise HTTPException(status_code=400, detail="请先选择或创建一个项目。")
        if not snapshot.get("memory_enabled"):
            raise HTTPException(status_code=400, detail="项目规划需要开启全局和当前会话的记忆。")
    run = ResearchRun(session_id=session_id, question=question,
                      round=await next_round_number(db, session_id),
                      mode=mode, options={**options, "prompt_version": PROMPT_VERSION,
                                          "discussion_protocol_version": DISCUSSION_PROTOCOL_VERSION,
                                          "model_response_protocol_version": MODEL_RESPONSE_PROTOCOL_VERSION},
                      context_snapshot=snapshot, status="queued")
    if mode == 'discussion':
        run.options = {**run.options, 'review_schedule': REVIEW_SCHEDULE, 'review_concurrency': 3, 'response_concurrency': 3}
    db.add(run)
    session.is_discussing = True
    session.phase = "proposal" if mode == "discussion" else "chat"
    await db.flush()
    await persist_context_evidence(db, run)
    return run


async def begin_run(db, run_id: str):
    """Check durable cancellation before the first paid call, including queued runs."""
    import asyncio
    run = await db.get(ResearchRun, run_id)
    if run is None:
        raise asyncio.CancelledError()
    await lock_session(db, run.session_id)
    await db.refresh(run, with_for_update=True)
    latest_id = await db.scalar(select(ResearchRun.id).where(ResearchRun.session_id == run.session_id)
                                .order_by(ResearchRun.round.desc()).limit(1).with_for_update())
    if run.status not in ("queued", "running") or latest_id != run.id:
        raise asyncio.CancelledError()
    run.status = "running"
    await db.commit()
    return run


async def finish_run(db, run_id: str, status: str, error: str | None = None):
    if status not in TERMINAL_STATUSES:
        raise ValueError("Invalid terminal run status")
    run = await db.get(ResearchRun, run_id)
    if run is None or run.status in TERMINAL_STATUSES:
        return
    session = await lock_session(db, run.session_id)
    await db.refresh(run, with_for_update=True)
    if run.status in TERMINAL_STATUSES:
        return False
    if run.status == "cancelling":
        status = "cancelled"
    run.status, run.error, run.finished_at = status, error, datetime.now()
    reading = (run.stats or {}).get('reading')
    if reading and any(item['status'] == 'running' for item in reading['documents']):
        run.stats = {**run.stats, 'reading': {**reading, 'revision': reading['revision'] + 1,
            'updated_at': datetime.now().isoformat(), 'documents': [
                {**item, 'status': 'cancelled' if status == 'cancelled' else 'failed'} if item['status'] == 'running' else item
                for item in reading['documents']]}}
    latest_id = await db.scalar(select(ResearchRun.id).where(ResearchRun.session_id == run.session_id)
                                .order_by(ResearchRun.round.desc()).limit(1).with_for_update())
    if latest_id == run_id:
        session.is_discussing = False
        session.phase = status
    await db.flush()
    return latest_id == run_id


async def recover_interrupted_runs(db):
    """Expose restart interruption; do not automatically repeat paid calls."""
    runs = (await db.scalars(select(ResearchRun).where(ResearchRun.status.in_(ACTIVE_STATUSES)))).all()
    for run in runs:
        # Restore a checkpoint plus its durable suffix, without another model call.
        messages = (await db.scalars(select(SessionMessage).where(
            SessionMessage.session_id == run.session_id, SessionMessage.round == run.round,
            SessionMessage.type == "ai"))).all()
        recovered = 0
        for message in messages:
            metadata = message.metadata_ or {}
            if metadata.get("run_id") != run.id or metadata.get("status") != "streaming":
                continue
            from app.services.discussion.text_stream import read_text_state
            state = await read_text_state(db, run.id, message.id)
            if state is not None:
                message.content = state.content
            message.metadata_ = {**metadata, "status": "cancelled" if run.status == "cancelling" else "interrupted"}
            recovered += 1
        if recovered:
            run.stats = {**(run.stats or {}), "recovered_messages": recovered}
        await finish_run(db, run.id, "interrupted", "服务已重启，本轮中断；可查看已保存内容后重新发起")
        sequence = (await db.scalar(select(func.coalesce(func.max(RunEvent.sequence), 0))
                                    .where(RunEvent.run_id == run.id))) + 1
        db.add(RunEvent(run_id=run.id, sequence=sequence, payload={
            "type": "cancel" if run.status == "cancelled" else "done", "status": run.status,
            "error": run.error, "session_id": run.session_id, "run_id": run.id,
            "sequence": sequence, "event_id": f"{run.id}:{sequence}",
        }))
    await db.execute(update(SearchTrace).where(SearchTrace.status.in_(("planning", "searching")))
                     .values(status="interrupted", error="服务重启，检索中断", finished_at=datetime.now()))
    await db.execute(update(RunUsage).where(RunUsage.status == "running").values(
        status="interrupted", reason="服务重启；未返回实际用量的调用继续保留预留额度", finished_at=datetime.now()))
    await db.execute(update(Session).where(Session.is_discussing.is_(True))
                     .values(is_discussing=False, phase="interrupted"))
    await db.commit()
