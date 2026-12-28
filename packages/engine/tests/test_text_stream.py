"""Persisted deltas must preserve text across replay, lost commits and restart."""
import asyncio
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import get_db
from app.main import create_app
from app.models.orm import SessionMessage
from app.models.research import ResearchRun, RunEvent
from app.services.discussion.finalization import Completion, RunFinalizer
from app.services.discussion.runs import recover_interrupted_runs
from app.services.discussion.stream_hub import StreamHub, stream_events
from app.services.discussion.text_stream import advance_text, read_text_state
from tests import test_runs as fixtures


class TextStreamTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.RunReliabilityTests.asyncSetUp
    asyncTearDown = fixtures.RunReliabilityTests.asyncTearDown

    async def seed(self, round=1):
        async with self.factory() as db:
            run = ResearchRun(session_id="session", round=round, question="模拟增量恢复", status="running")
            db.add(run)
            await db.flush()
            message = SessionMessage(id=f"answer-{round}", session_id="session", type="ai", model_id="one",
                phase="chat", round=round, content="", metadata_={"run_id": run.id, "status": "streaming"})
            db.add(message)
            await db.commit()
        StreamHub.reset_session("session", run.id)
        return run, message

    async def chunks(self, run, message, count=100):
        clock = 1000.0
        with patch("app.services.discussion.stream_hub.time", SimpleNamespace(monotonic=lambda: clock)):
            for index in range(1, count + 1):
                clock += .21
                await StreamHub.put("session", {"type": "chunk", "msg_id": message.id,
                    "content": "中文😀e\u0301\n" * index}, run_id=run.id)

    async def terminal(self, run):
        await StreamHub.put("session", {"type": "done", "status": "done"}, run_id=run.id)
        StreamHub.close_session("session", run_id=run.id)

    async def test_checkpoints_deltas_unicode_and_legacy_cursor_replay(self):
        run, message = await self.seed()
        await self.chunks(run, message)
        await self.terminal(run)
        events = [event async for event in stream_events("session", protocol=2)]
        self.assertEqual(sum(event["type"] == "chunk" for event in events), 4)
        self.assertEqual(sum(event["type"] == "delta" for event in events), 96)
        state = None
        for event in events[:-1]:
            state = advance_text(state, event)
        self.assertEqual(state.content, "中文😀e\u0301\n" * 100)
        for cursor in (0, 1, 17, 32, 33, 98):
            legacy = [event async for event in stream_events("session", f"{run.id}:{cursor}")]
            self.assertEqual([event["sequence"] for event in legacy], list(range(cursor + 1, 102)))
            for event in legacy[:-1]:
                self.assertEqual(event["type"], "chunk")
                self.assertEqual(event["content"], "中文😀e\u0301\n" * event["sequence"])
        self.assertEqual(StreamHub._channels["session"].text_states, {})
        self.assertEqual(self.engine.pool.checkedout(), 0)

    async def test_unknown_commit_outcome_reconciles_text_before_encoding_next_delta(self):
        for committed_first in (False, True):
            run, message = await self.seed(round=1 if committed_first else 2)
            clock = 1000.0
            stalled = False
            entered = asyncio.Event()
            class UncertainSession(AsyncSession):
                async def commit(self):
                    nonlocal stalled
                    target = any(isinstance(item, RunEvent) and item.payload["type"] == "delta" for item in self.new)
                    if target and not stalled:
                        stalled = True
                        if committed_first:
                            await super().commit()
                        entered.set()
                        await asyncio.Future()
                    await super().commit()
            factory = async_sessionmaker(self.engine, class_=UncertainSession, expire_on_commit=False)
            async def put(content):
                return await StreamHub.put("session", {"type": "chunk", "msg_id": message.id, "content": content}, run_id=run.id)
            with patch("app.services.discussion.stream_hub.time", SimpleNamespace(monotonic=lambda: clock)), patch("app.core.database.AsyncSessionLocal", factory):
                await put("前文😀")
                clock += .21
                writing = asyncio.create_task(put("前文😀中段"))
                try:
                    await asyncio.wait_for(entered.wait(), 3)
                    writing.cancel()
                    await asyncio.gather(writing, return_exceptions=True)
                finally:
                    if not writing.done(): writing.cancel()
                clock += .21
                await put("前文😀中段结尾")
            async with self.factory() as db:
                state = await read_text_state(db, run.id, message.id)
                saved = (await db.scalars(select(RunEvent).where(RunEvent.run_id == run.id).order_by(RunEvent.sequence))).all()
            self.assertEqual(state.content, "前文😀中段结尾")
            self.assertEqual([item.sequence for item in saved], list(range(1, (4 if committed_first else 3))))
            self.assertEqual(saved[-1].payload["base_sequence"], 2 if committed_first else 1)

    async def test_restart_and_finalizer_restore_suffix_after_checkpoint(self):
        for restart in (True, False):
            run, message = await self.seed(round=1 if restart else 2)
            await self.chunks(run, message, 35)
            # A model error can be journaled after saving its partial DB row
            # failed. Its error label must not replace the generated answer.
            await StreamHub.put("session", {"type": "error", "msg_id": message.id,
                "content": "连接失败", "model_id": "one", "phase": "chat", "round": run.round}, run_id=run.id)
            if restart:
                StreamHub.remove_session("session")
                async with self.factory() as db:
                    await recover_interrupted_runs(db)
            else:
                self.assertTrue(await RunFinalizer.submit(Completion("session", run.id, "cancelled")))
            async with self.factory() as db:
                saved = await db.get(SessionMessage, message.id)
                self.assertEqual(saved.content, "中文😀e\u0301\n" * 35)
                self.assertEqual(saved.metadata_["status"], "interrupted" if restart else "cancelled")

    async def test_rewritten_text_forces_snapshot_and_invalid_chain_is_not_invented(self):
        run, message = await self.seed()
        await self.chunks(run, message, 3)
        StreamHub._channels["session"].chunk_times.clear()
        await StreamHub.put("session", {"type": "chunk", "msg_id": message.id, "content": "替换旧回答"}, run_id=run.id)
        self.assertEqual(StreamHub._channels["session"].events[-1]["type"], "chunk")
        async with self.factory() as db:
            db.add(RunEvent(run_id=run.id, sequence=5, payload={"type": "delta", "msg_id": message.id,
                "sequence": 5, "base_sequence": 2, "delta": "不应拼接"}))
            await db.commit()
            self.assertIsNone(await read_text_state(db, run.id, message.id))

    async def test_parallel_messages_and_throttled_tokens_have_separate_predecessors(self):
        run, message = await self.seed()
        clock = 1000.0
        with patch("app.services.discussion.stream_hub.time", SimpleNamespace(monotonic=lambda: clock)):
            for suffix in ("甲", "乙"):
                await StreamHub.put("session", {"type": "chunk", "msg_id": message.id + suffix, "content": suffix}, run_id=run.id)
            clock += .05
            await StreamHub.put("session", {"type": "chunk", "msg_id": message.id + "甲", "content": "甲略过"}, run_id=run.id)
            clock += .21
            for suffix in ("甲", "乙"):
                await StreamHub.put("session", {"type": "chunk", "msg_id": message.id + suffix, "content": suffix + "略过与后续😀"}, run_id=run.id)
        events = list(StreamHub._channels["session"].events)
        self.assertEqual(len(events), 4)
        self.assertEqual([event["base_sequence"] for event in events[2:]], [1, 2])
        async with self.factory() as db:
            for suffix in ("甲", "乙"):
                self.assertEqual((await read_text_state(db, run.id, message.id + suffix)).content, suffix + "略过与后续😀")

    async def test_http_protocol_negotiation_for_both_endpoints(self):
        run, message = await self.seed()
        await self.chunks(run, message, 3)
        await self.terminal(run)
        app = create_app()
        async def database():
            async with self.factory() as db: yield db
        app.dependency_overrides[get_db] = database
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            for path in ("/api/chat/stream/session", "/api/discussion/stream/session"):
                for query, expected in (("", "chunk"), ("?protocol=1", "chunk"), ("?protocol=2", "delta")):
                    response = await client.get(path + query)
                    self.assertEqual(response.status_code, 200, response.text)
                    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
                    self.assertEqual(events[1]["type"], expected)
                self.assertEqual((await client.get(path + "?protocol=3")).status_code, 422)
        self.assertEqual(self.engine.pool.checkedout(), 0)


@unittest.skipUnless(os.environ.get("RUN_MYSQL_CONCURRENCY") == "1", "Set RUN_MYSQL_CONCURRENCY=1 for isolated MySQL")
class MySQLTextStreamTests(TextStreamTests):
    mysql = True
