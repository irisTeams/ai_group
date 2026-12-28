"""Broadcast events with bounded live queues and persistent run-scoped replay."""
import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass, field

from anyio import CancelScope
from app.services.discussion.text_stream import TextState, encode_chunk, remember_text, advance_text, read_text_state

logger = logging.getLogger(__name__)


@dataclass
class Channel:
    run_id: str | None = None
    sequence: int = 0
    closed: bool = False
    updated_at: float = field(default_factory=time.monotonic)
    events: deque = field(default_factory=lambda: deque(maxlen=1500))
    subscribers: set = field(default_factory=set)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    chunk_times: dict = field(default_factory=dict)
    text_states: dict[str, TextState] = field(default_factory=dict)
    terminal_event: dict | None = None
    reconcile_sequence: bool = False


class StreamHub:
    _channels: dict[str, Channel] = {}
    CHUNK_INTERVAL = .2
    COMPLETION_TIMEOUT = 3

    @classmethod
    def _channel(cls, session_id: str) -> Channel:
        if session_id not in cls._channels:
            cls._channels[session_id] = Channel()
        return cls._channels[session_id]

    @classmethod
    async def restore_session(cls, db, session_id: str, is_running: bool):
        if session_id in cls._channels:
            return
        from sqlalchemy import select, func
        from app.models.research import ResearchRun, RunEvent
        run = await db.scalar(select(ResearchRun).where(ResearchRun.session_id == session_id)
                              .order_by(ResearchRun.round.desc()).limit(1))
        channel = Channel(run_id=run.id if run else None, closed=not is_running)
        if run:
            channel.sequence = await db.scalar(select(func.coalesce(func.max(RunEvent.sequence), 0))
                                                .where(RunEvent.run_id == run.id))
            if not is_running:
                channel.terminal_event = {"type": "cancel" if run.status == "cancelled" else "done",
                                          "status": run.status, "error": run.error,
                                          "session_id": session_id, "run_id": run.id}
        cls._channels.setdefault(session_id, channel)

    @classmethod
    def reset_session(cls, session_id: str, run_id: str | None = None):
        now = time.monotonic()
        for key, channel in list(cls._channels.items()):
            if channel.closed and not channel.subscribers and now - channel.updated_at > 600:
                cls._channels.pop(key, None)
        previous = cls._channels.get(session_id)
        if previous:
            for queue in previous.subscribers:
                cls._enqueue(queue, {"type": "resync"})
        cls._channels[session_id] = Channel(run_id=run_id)

    @staticmethod
    def _enqueue(queue: asyncio.Queue, event: dict):
        if queue.full():
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait({"type": "resync"})
        else:
            queue.put_nowait(event)

    @classmethod
    def chunk_due(cls, session_id: str, message_id: str, *, run_id: str | None = None) -> bool:
        """Cheap hint for producers before joining text or contending for the stream lock."""
        channel = cls._channels.get(session_id)
        if channel is None:
            return run_id is None
        if channel.closed or channel.run_id != run_id:
            return False
        last = channel.chunk_times.get(message_id)
        return last is None or time.monotonic() - last >= cls.CHUNK_INTERVAL

    @classmethod
    async def put(cls, session_id: str, event: dict, *, run_id: str | None = None) -> bool:
        channel = cls._channel(session_id)
        async with channel.lock:
            if channel.closed or channel.run_id != run_id or cls._channels.get(session_id) is not channel:
                return False
            if channel.reconcile_sequence and channel.run_id:
                # A timed-out commit may already be durable. Recover its event
                # and sequence before allocating another one; never reuse it.
                from sqlalchemy import select
                from app.core.database import AsyncSessionLocal
                from app.models.research import RunEvent
                async with AsyncSessionLocal() as db:
                    saved = list((await db.scalars(select(RunEvent).where(
                        RunEvent.run_id == channel.run_id, RunEvent.sequence > channel.sequence)
                        .order_by(RunEvent.sequence))).all())
                for stored in saved:
                    item = stored.payload
                    remember_text(channel.text_states, item)
                    channel.sequence = stored.sequence
                    channel.events.append(item)
                    for queue in channel.subscribers:
                        cls._enqueue(queue, item)
                    if item.get("type") in ("done", "cancel") or (item.get("type") == "error" and not item.get("msg_id")):
                        channel.terminal_event, channel.closed = item, True
                        channel.text_states.clear()
                channel.reconcile_sequence = False
                if channel.closed:
                    return False
            now = time.monotonic()
            if event.get("type") == "chunk":
                msg_id = event.get("msg_id")
                last = channel.chunk_times.get(msg_id)
                if last is not None and now - last < cls.CHUNK_INTERVAL:
                    return True
                channel.chunk_times[msg_id] = now
                event = encode_chunk(event, channel.text_states.get(msg_id))
            sequence = channel.sequence + 1
            item = {**event, "session_id": session_id, "run_id": channel.run_id,
                    "sequence": sequence, "event_id": f"{channel.run_id or 'live'}:{sequence}"}
            if channel.run_id:
                from app.core.database import AsyncSessionLocal
                from app.models.research import RunEvent
                try:
                    async with AsyncSessionLocal() as db:
                        db.add(RunEvent(run_id=channel.run_id, sequence=sequence, payload=item))
                        await db.commit()
                except BaseException:
                    channel.reconcile_sequence = True
                    raise
            remember_text(channel.text_states, item)
            channel.sequence = sequence
            channel.updated_at = now
            channel.events.append(item)
            if item.get("type") in ("done", "cancel") or (item.get("type") == "error" and not item.get("msg_id")):
                channel.terminal_event = item
                channel.text_states.clear()
            for queue in channel.subscribers:
                cls._enqueue(queue, item)
            return True

    @classmethod
    async def publish_completion(cls, session_id: str, event: dict, *, run_id: str | None):
        """A failed notification cannot invalidate an already committed answer.

        The terminal event triggers an authoritative snapshot reload. Retrying a
        notification after an ambiguous commit could issue duplicate events.
        """
        try:
            async with asyncio.timeout(cls.COMPLETION_TIMEOUT):
                await cls.put(session_id, event, run_id=run_id)
        except Exception as error:
            logger.warning("回答已保存，完成事件暂未送达，终态快照将恢复正文，%s", type(error).__name__)

    @classmethod
    def publish_saved_terminal(cls, session_id: str, event: dict):
        """Broadcast a terminal event already committed with the run's state.

        Called under the channel lock by RunFinalizer, including after a retry.
        """
        channel = cls._channels.get(session_id)
        if channel is None or channel.run_id != event.get("run_id"):
            return
        channel.sequence = max(channel.sequence, event["sequence"])
        channel.updated_at = time.monotonic()
        channel.terminal_event = event
        channel.closed = True
        channel.text_states.clear()
        channel.events.append(event)
        for queue in channel.subscribers:
            cls._enqueue(queue, event)

    @classmethod
    def close_session(cls, session_id: str, *, run_id: str | None = None):
        channel = cls._channel(session_id)
        if channel.closed or channel.run_id != run_id:
            return
        channel.closed = True
        channel.text_states.clear()
        channel.updated_at = time.monotonic()
        last = channel.events[-1] if channel.events else {}
        terminal = last.get("type") in ("done", "cancel") or (last.get("type") == "error" and not last.get("msg_id"))
        if not terminal:
            # A missing terminal event is not proof of success. Resync from DB.
            item = channel.terminal_event or {"type": "resync" if channel.run_id else "done",
                                               "session_id": session_id, "run_id": channel.run_id}
            channel.events.append(item)
            for queue in channel.subscribers:
                cls._enqueue(queue, item)

    @classmethod
    def remove_session(cls, session_id: str):
        channel = cls._channels.pop(session_id, None)
        if channel:
            for queue in channel.subscribers:
                cls._enqueue(queue, {"type": "resync"})

    @classmethod
    def is_closed(cls, session_id: str) -> bool:
        return cls._channel(session_id).closed


async def stream_events(session_id: str, after: str | None = None, *, protocol: int = 1):
    """v2 sends durable deltas; legacy clients still receive cumulative chunks."""
    states = {}
    events = _stream_events(session_id, after)
    try:
        async for event in events:
            if protocol == 1:
                if event.get("type") == "delta":
                    message_id = event["msg_id"]
                    previous = states.get(message_id)
                    if previous is None or previous.sequence != event["base_sequence"]:
                        from app.core.database import AsyncSessionLocal
                        async def restore():
                            async with AsyncSessionLocal() as db:
                                return await read_text_state(db, event["run_id"], message_id, event["base_sequence"])
                        with CancelScope(shield=True):
                            previous = await asyncio.wait_for(restore(), 5)
                    try:
                        state = advance_text(previous, event)
                    except ValueError:
                        yield {"type": "resync"}
                        return
                    states[message_id] = state
                    event = {**{key: value for key, value in event.items() if key not in ("delta", "base_sequence")},
                             "type": "chunk", "content": state.content}
                else:
                    remember_text(states, event)
            yield event
    finally:
        await events.aclose()


async def _stream_events(session_id: str, after: str | None = None):
    channel = StreamHub._channel(session_id)
    queue = asyncio.Queue(maxsize=200)
    # Subscribe before loading history; deduplicate the overlap by sequence.
    channel.subscribers.add(queue)
    seen = 0
    try:
        if after:
            cursor_run, _, cursor_sequence = after.rpartition(":")
            if cursor_run == (channel.run_id or "live") and cursor_sequence.isdigit():
                seen = int(cursor_sequence)
            else:
                yield {"type": "resync"}
                return
            if seen > channel.sequence:
                yield {"type": "resync"}
                return
        if channel.run_id:
            from sqlalchemy import select
            from app.core.database import AsyncSessionLocal
            from app.models.research import RunEvent
            boundary = channel.sequence
            async def read_page(cursor):
                async with AsyncSessionLocal() as db:
                    saved = (await db.scalars(select(RunEvent).where(
                        RunEvent.run_id == channel.run_id, RunEvent.sequence > cursor,
                        RunEvent.sequence <= boundary).order_by(RunEvent.sequence).limit(200))).all()
                    return [event.payload for event in saved]

            async def saved_pages():
                cursor = seen
                while cursor < boundary:
                    # Starlette disconnects use level cancellation. Let this
                    # bounded read return its connection before propagating it;
                    # do not hold a cancel scope across a generator yield.
                    with CancelScope(shield=True):
                        batch = await asyncio.wait_for(read_page(cursor), timeout=5)
                    if not batch:
                        return
                    for item in batch:
                        cursor = item["sequence"]
                        yield item
            history = saved_pages()
        else:
            async def live_history():
                for item in list(channel.events):
                    yield item
            history = live_history()
        terminal = False
        async for event in history:
            if event.get("sequence", seen + 1) <= seen:
                continue
            seen = event.get("sequence", seen)
            yield event
            terminal = event.get("type") in ("done", "cancel") or (
                event.get("type") == "error" and not event.get("msg_id"))
            if terminal:
                return
        if channel.closed:
            yield channel.terminal_event or {"type": "resync" if channel.run_id else "done",
                                             "session_id": session_id, "run_id": channel.run_id}
            return
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=20)
            except asyncio.TimeoutError:
                yield {"type": "heartbeat"}
                continue
            if event.get("sequence", seen + 1) <= seen:
                continue
            seen = event.get("sequence", seen)
            yield event
            event_type = event.get("type")
            if event_type in ("done", "cancel", "resync") or (event_type == "error" and not event.get("msg_id")):
                return
    finally:
        channel.subscribers.discard(queue)
