"""SSE listeners must not reserve database connections while waiting for events."""
import unittest
import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from anyio import CancelScope
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.research import ResearchRun, RunEvent
from app.routers.discussion import stream_discussion
from app.routers.single_chat import stream_single_chat
from app.services.discussion.stream_hub import StreamHub, stream_events
from tests import test_runs as fixtures


class StreamConnectionTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.RunReliabilityTests.asyncSetUp
    asyncTearDown = fixtures.RunReliabilityTests.asyncTearDown

    async def test_stream_handshake_releases_connection_before_listening(self):
        for endpoint in (stream_discussion, stream_single_chat):
            with self.subTest(endpoint=endpoint.__name__):
                async with self.factory() as db:
                    response = await endpoint("session", SimpleNamespace(headers={}), db=db)
                    try:
                        self.assertEqual(self.engine.pool.checkedout(), 0)
                    finally:
                        await response.body_iterator.aclose()

    async def test_disconnect_during_replay_finishes_database_cleanup(self):
        async with self.factory() as db:
            run = ResearchRun(session_id="session", round=1, question="isolated replay", status="running")
            db.add(run)
            await db.commit()
        StreamHub.reset_session("session", run.id)
        await StreamHub.put("session", {"type": "phase", "phase": "proposal"}, run_id=run.id)
        closed = []
        with CancelScope() as disconnect:
            class SlowReplaySession(AsyncSession):
                async def scalars(self, *args, **kwargs):
                    result = await super().scalars(*args, **kwargs)
                    disconnect.cancel()
                    await asyncio.sleep(.02)
                    return result

                async def close(self):
                    await super().close()
                    closed.append(True)
            factory = async_sessionmaker(self.engine, class_=SlowReplaySession, expire_on_commit=False)
            events = stream_events("session")
            with patch("app.core.database.AsyncSessionLocal", factory):
                async for _ in events:
                    await asyncio.sleep(0)
        await events.aclose()
        self.assertEqual(closed, [True])
        self.assertEqual(self.engine.pool.checkedout(), 0)
        self.assertEqual(len(StreamHub._channels["session"].subscribers), 0)

    async def test_timeout_after_event_commit_does_not_reuse_sequence_or_lose_replay(self):
        async with self.factory() as db:
            run = ResearchRun(session_id="session", round=1, question="isolated event commit", status="running")
            db.add(run)
            await db.commit()
        StreamHub.reset_session("session", run.id)
        stalled = False
        committed = asyncio.Event()
        class LostAcknowledgmentSession(AsyncSession):
            async def commit(self):
                nonlocal stalled
                event_write = any(isinstance(item, RunEvent) for item in self.new)
                await super().commit()
                if event_write and not stalled:
                    stalled = True
                    committed.set()
                    await asyncio.Future()
        factory = async_sessionmaker(self.engine, class_=LostAcknowledgmentSession, expire_on_commit=False)
        with patch("app.core.database.AsyncSessionLocal", factory):
            writing = asyncio.create_task(StreamHub.put("session", {"type": "phase", "phase": "proposal"}, run_id=run.id))
            try:
                await asyncio.wait_for(committed.wait(), 3)
                with self.assertRaises(asyncio.TimeoutError):
                    await asyncio.wait_for(writing, .03)
            finally:
                if not writing.done():
                    writing.cancel()
                await asyncio.gather(writing, return_exceptions=True)
            self.assertTrue(await StreamHub.put("session", {"type": "phase", "phase": "debate"}, run_id=run.id))
            events = stream_events("session")
            try:
                recovered = [await anext(events), await anext(events)]
            finally:
                await events.aclose()
        self.assertEqual([event["sequence"] for event in recovered], [1, 2])
        self.assertEqual([event["phase"] for event in recovered], ["proposal", "debate"])
        self.assertEqual(StreamHub._channels["session"].sequence, 2)
