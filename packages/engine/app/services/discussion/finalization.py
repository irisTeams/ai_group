"""Atomic terminal records with local retry, independent of model resources.

Only persistence is retried. A restart recovers any remaining active run as
interrupted; it never repeats generation or requires storing API credentials.
"""
import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select

from app.models.orm import Session, SessionMessage
from app.models.research import ResearchRun, RunEvent, SearchTrace
from app.models.run_budget import RunUsage
from app.repositories.sessions import count_messages
from app.services.discussion.runs import finish_run
from app.services.discussion.stream_hub import StreamHub

logger = logging.getLogger(__name__)


async def close_resource(resource, timeout=3):
    if resource is not None:
        try:
            await asyncio.wait_for(resource.close(), timeout)
        except Exception as exc:
            logger.warning("资源关闭未完成: %s", type(exc).__name__)


async def rollback_safely(db):
    try:
        await asyncio.wait_for(db.rollback(), 3)
    except Exception as exc:
        logger.warning("工作事务回滚失败: %s", type(exc).__name__)


@dataclass
class Completion:
    session_id: str
    run_id: str
    status: str
    error: str | None = None
    partial_messages: dict[str, str] = field(default_factory=dict, repr=False)
    partial_metadata: dict[str, dict] = field(default_factory=dict, repr=False)


class RunFinalizer:
    _pending: dict[str, Completion] = {}
    _task: asyncio.Task | None = None
    retry_interval = 2

    @classmethod
    async def submit(cls, completion: Completion):
        cls._pending.setdefault(completion.run_id, completion)
        try:
            if await cls._attempt(cls._pending[completion.run_id]):
                cls._pending.pop(completion.run_id, None)
                return True
            return False
        finally:
            if cls._pending and (cls._task is None or cls._task.done()):
                cls._task = asyncio.create_task(cls._retry_pending(), name="run-finalization")

    @classmethod
    async def _retry_pending(cls):
        delay = cls.retry_interval
        while cls._pending:
            await asyncio.sleep(delay)
            for run_id, completion in list(cls._pending.items()):
                if await cls._attempt(completion):
                    cls._pending.pop(run_id, None)
            delay = min(15, max(cls.retry_interval, delay * 2))

    @classmethod
    async def shutdown(cls):
        if cls._task is not None and not cls._task.done():
            cls._task.cancel()
            await asyncio.gather(cls._task, return_exceptions=True)
        cls._task = None
        cls._pending.clear()

    @classmethod
    async def _attempt(cls, completion):
        try:
            # The stream lock prevents an event from racing the terminal sequence.
            async with asyncio.timeout(5):
                channel = StreamHub._channels.get(completion.session_id)
                async with channel.lock if channel else asyncio.Lock():
                    event = await cls._write(completion)
                    if event:
                        StreamHub.publish_saved_terminal(completion.session_id, event)
                    elif channel:
                        StreamHub.close_session(completion.session_id, run_id=completion.run_id)
            return True
        except Exception as exc:
            logger.warning("结果保存暂未完成，将重试收尾: %s", type(exc).__name__)
            return False

    @staticmethod
    async def _write(completion):
        from app.core.database import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            run = await db.get(ResearchRun, completion.run_id)
            if run is None:
                return None
            owned = await finish_run(db, run.id, completion.status, completion.error)
            # finish_run holds the session and run locks. Repeated attempts only
            # fill missing final events; they cannot overwrite a committed result.
            messages = (await db.scalars(select(SessionMessage).where(
                SessionMessage.session_id == run.session_id, SessionMessage.round == run.round,
                SessionMessage.type == "ai"))).all()
            incomplete = 0
            for message in messages:
                metadata = message.metadata_ or {}
                if metadata.get("run_id") != run.id or metadata.get("status") != "streaming":
                    continue
                content = completion.partial_messages.get(message.id)
                if content is None:
                    from app.services.discussion.text_stream import read_text_state
                    state = await read_text_state(db, run.id, message.id)
                    content = state.content if state else None
                if isinstance(content, str):
                    message.content = content
                message.metadata_ = {**metadata, **completion.partial_metadata.get(message.id, {}),
                                     "status": "cancelled" if run.status == "cancelled" else "failed"}
                incomplete += 1
            if incomplete and owned and run.status == "done":
                run.status = "partial" if any((m.metadata_ or {}).get("status") == "complete" for m in messages) else "failed"
                run.error = "部分输出未完成，已保留可用内容。"
            traces = (await db.scalars(select(SearchTrace).where(
                SearchTrace.run_id == run.id, SearchTrace.status.in_(("planning", "searching"))))).all()
            for trace in traces:
                trace.status = "cancelled" if run.status == "cancelled" else "failed"
                trace.error, trace.finished_at = "本轮已结束，检索未完成", datetime.now()
            if (run.stats or {}).get("memory_extraction") == "running":
                run.stats = {**run.stats, "memory_extraction": "cancelled" if run.status == "cancelled" else "failed"}
            unsettled = (await db.scalars(select(RunUsage).where(RunUsage.run_id == run.id,
                RunUsage.status == "running", RunUsage.phase != "session_title"))).all()
            for call in unsettled:
                call.status = "unreported"
                call.finished_at = datetime.now()
                call.reason = "调用已结束但实际用量未保存，保留预留额度"
            if owned:
                session = await db.get(Session, run.session_id)
                session.phase = run.status
                session.message_count = await count_messages(db, run.session_id)
            last_event = await db.scalar(select(RunEvent).where(RunEvent.run_id == run.id)
                                         .order_by(RunEvent.sequence.desc()).limit(1))
            if last_event and last_event.payload.get("type") in ("done", "cancel"):
                event = last_event.payload
            else:
                sequence = last_event.sequence + 1 if last_event else 1
                event = {"type": "cancel" if run.status == "cancelled" else "done", "status": run.status,
                         "error": run.error, "session_id": run.session_id, "run_id": run.id,
                         "sequence": sequence, "event_id": f"{run.id}:{sequence}"}
                db.add(RunEvent(run_id=run.id, sequence=sequence, payload=event))
            await db.commit()
            return event
