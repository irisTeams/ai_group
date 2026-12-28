"""Stage barriers exercise real orchestration, cancellation and concurrent replay.

Providers are synthetic; the database, AutoGen agents, budgets and stream hub are
real. No elapsed sleep determines when to cancel or when a provider may reply.
"""
import asyncio
import os
import re
import unittest
from unittest.mock import patch
from uuid import uuid4

from autogen_core.models import CreateResult, RequestUsage
from autogen_ext.models.replay import ReplayChatCompletionClient
from fastapi import HTTPException
from sqlalchemy import select

from app.models.orm import Session, SessionMessage
from app.models.research import EvidenceItem, ResearchRun, RunEvent, SearchTrace
from app.models.run_budget import RunUsage
from app.models.web_search import WebResult
from app.routers.discussion_cancel import CancelRequest, cancel_discussion
from app.services.discussion.debate_service import DiscussionService
from app.services.discussion.finalization import Completion, RunFinalizer
from app.services.discussion.stream_hub import StreamHub, stream_events
from app.services.web_search.research import IndependentResearch
from tests import test_runs as fixtures


async def until(predicate):
    async with asyncio.timeout(8):
        while not predicate():
            await asyncio.sleep(.01)


class StageGate:
    def __init__(self, stage, stubborn):
        self.stage, self.stubborn = stage, stubborn
        self.expected = 2 if stage in ("search_plan", "web_search", "proposal", "review", "response") else 1
        self.entered = 0
        self.reached, self.release = asyncio.Event(), asyncio.Event()

    async def wait(self, token=None):
        self.entered += 1
        if self.entered == self.expected:
            self.reached.set()
        future = asyncio.create_task(self.release.wait())
        if token is not None:
            token.link_future(future)
        try:
            await future
        except asyncio.CancelledError:
            if not self.stubborn:
                raise
            # Simulate an upstream that accepts cancellation but returns anyway.
            await self.release.wait()


class LifecycleMatrixTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    start = fixtures.RunReliabilityTests.start

    async def asyncSetUp(self):
        await fixtures.RunReliabilityTests.asyncSetUp(self)
        async with self.factory() as db:
            session = await db.get(Session, "session")
            session.title = "Lifecycle fixture"
            await db.commit()

    async def asyncTearDown(self):
        await RunFinalizer.shutdown()
        await fixtures.RunReliabilityTests.asyncTearDown(self)

    async def scenario(self, stage, stubborn):
        gate = StageGate(stage, stubborn)
        calls, clients = [], []

        class Client(ReplayChatCompletionClient):
            def __init__(self, model):
                super().__init__(["unused"])
                self.model_id, self.closed = model.id, False
                clients.append(self)

            async def close(self):
                self.closed = True

            async def create(self, messages, **kwargs):
                calls.append((self.model_id, "search_plan"))
                if stage == "search_plan":
                    await gate.wait(kwargs.get("cancellation_token"))
                return CreateResult(content='{"queries":["official ' + self.model_id + '"]}',
                    finish_reason="stop", cached=False, usage=RequestUsage(prompt_tokens=12, completion_tokens=8))

            async def create_stream(self, messages, **kwargs):
                system = messages[0].content
                if "唯一一次作者回应" in system:
                    kind = "response"
                    own = "P1-C1" if self.model_id == "one" else "P2-C1"
                    body = f"[回应 {own}|待核实] 费用仍需确认。"
                elif "「提案层」" in system:
                    kind = "proposal"
                    prefix = re.search(r"\[(P\d+)-C1\|事实\]", system)[1]
                    body = f"[{prefix}-C1|建议] 在预算内比较课程。"
                elif "「辩论层」" in system:
                    kind = "review"
                    other = "P2-C1" if self.model_id == "one" else "P1-C1"
                    body = f"[质疑 {other}] 材料费是否超出预算？"
                else:
                    kind, body = "aggregation", "核实费用后再决定。"
                calls.append((self.model_id, kind))
                if stage == kind:
                    yield "已经生成的部分回答🙂。"
                    await gate.wait(kwargs.get("cancellation_token"))
                    yield "STOPPED-UPSTREAM-MUST-NOT-APPEAR"
                else:
                    yield body
                yield CreateResult(content=body, finish_reason="stop", cached=False,
                                   usage=RequestUsage(prompt_tokens=40, completion_tokens=12))

        async def search(connection, query):
            calls.append((query, "web_search"))
            if stage == "web_search":
                await gate.wait()
            return [WebResult(title="Synthetic official source", url="https://example.com/" + query[-3:],
                              excerpt="Synthetic fee evidence; no real provider involved.")]

        receipt, tasks = await self.start(uuid4(), mode="discussion", web_search=True)
        run_id = receipt["run_id"]
        first, second = [], []

        async def listen(bucket, after=None):
            async for event in stream_events("session", after, protocol=2):
                bucket.append(event)

        subscriptions = [asyncio.create_task(listen(first)), asyncio.create_task(listen(second))]
        worker = None
        try:
            await until(lambda: len(StreamHub._channels["session"].subscribers) == 2)
            with patch("app.services.discussion.debate_service.create_model_client", side_effect=Client), \
                 patch("app.services.discussion.debate_service.IndependentResearch",
                       side_effect=lambda factory: IndependentResearch(factory, search)):
                worker = asyncio.create_task(tasks())
                await asyncio.wait_for(gate.reached.wait(), 15)
                await until(lambda: bool(first) and bool(second) and first[-1] == second[-1]
                            and first[-1].get("sequence") == StreamHub._channels["session"].sequence)
                before_cancel = list(calls)
                cursor = second[-1]["event_id"]
                subscriptions[1].cancel()
                await asyncio.gather(subscriptions[1], return_exceptions=True)
                await until(lambda: len(StreamHub._channels["session"].subscribers) == 1)
                # Rejoin in the middle of the active stage, using its durable cursor.
                subscriptions[1] = asyncio.create_task(listen(second, cursor))
                await until(lambda: len(StreamHub._channels["session"].subscribers) == 2)
                async with self.factory() as db:
                    await cancel_discussion("session", CancelRequest(run_id=run_id), db)
                if stubborn:
                    async with self.factory() as db:
                        self.assertTrue((await db.get(Session, "session")).is_discussing)
                        self.assertEqual((await db.get(ResearchRun, run_id)).status, "cancelling")
                    with self.assertRaises(HTTPException) as busy:
                        await self.start(uuid4(), mode="discussion")
                    self.assertEqual(busy.exception.status_code, 409)
                gate.release.set()
                await asyncio.wait_for(worker, 15)
                await asyncio.wait_for(asyncio.gather(*subscriptions), 8)
                self.assertEqual(calls, before_cancel, "Cancellation dispatched another provider call")
                self.assertTrue(all(client.closed for client in clients))
        finally:
            gate.release.set()
            for task in [worker, *subscriptions]:
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(*(task for task in [worker, *subscriptions] if task is not None), return_exceptions=True)

        async with self.factory() as db:
            run = await db.get(ResearchRun, run_id)
            self.assertEqual(run.status, "cancelled")
            self.assertFalse((await db.get(Session, "session")).is_discussing)
            events = [item.payload for item in (await db.scalars(select(RunEvent).where(
                RunEvent.run_id == run_id).order_by(RunEvent.sequence))).all()]
            messages = list((await db.scalars(select(SessionMessage).where(
                SessionMessage.session_id == "session", SessionMessage.round == run.round,
                SessionMessage.type == "ai"))).all())
            usages = list((await db.scalars(select(RunUsage).where(RunUsage.run_id == run_id))).all())
            traces = list((await db.scalars(select(SearchTrace).where(SearchTrace.run_id == run_id))).all())
            sources = list((await db.scalars(select(EvidenceItem).where(EvidenceItem.run_id == run_id))).all())
        self.assertEqual(first, events)
        self.assertEqual(second, events)
        self.assertEqual([e["sequence"] for e in events], list(range(1, len(events) + 1)))
        self.assertEqual([e["type"] for e in events if e["type"] in ("done", "cancel")], ["cancel"])
        self.assertTrue(all(row.status != "running" for row in usages))
        self.assertTrue(all((message.metadata_ or {}).get("status") != "streaming" for message in messages))
        self.assertNotIn("STOPPED-UPSTREAM-MUST-NOT-APPEAR", str(events) + str([m.content for m in messages]))
        if stage in ("search_plan", "web_search"):
            self.assertEqual(sources, [], "Cancelled search persisted its late evidence")
            self.assertEqual([trace.status for trace in traces], ["cancelled", "cancelled"])
            self.assertEqual(messages, [])
        else:
            partial = [message for message in messages if message.metadata_.get("status") == "cancelled"]
            self.assertEqual(len(partial), gate.expected)
            self.assertTrue(all(message.content == "已经生成的部分回答🙂。" for message in partial))
        self.assertNotIn(("session", run_id), DiscussionService._tokens_by_session)
        self.assertNotIn(("session", run_id), DiscussionService._cancelled_sessions)
        self.assertEqual(len(StreamHub._channels["session"].subscribers), 0)
        self.assertEqual(self.engine.pool.checkedout(), 0)
        # A stale stop from either window cannot cancel the following round.
        following, _ = await self.start(uuid4(), mode="discussion")
        async with self.factory() as db:
            with self.assertRaises(HTTPException) as stale:
                await cancel_discussion("session", CancelRequest(run_id=run_id), db)
            self.assertEqual(stale.exception.status_code, 409)
        await RunFinalizer.submit(Completion("session", following["run_id"], "cancelled"))

    async def check_stage(self, stage):
        for stubborn in (False, True):
            with self.subTest(stage=stage, ignores_cancellation=stubborn):
                await self.scenario(stage, stubborn)

    async def test_cancel_query_planning(self):
        await self.check_stage("search_plan")

    async def test_cancel_web_search(self):
        await self.check_stage("web_search")

    async def test_cancel_parallel_proposals(self):
        await self.check_stage("proposal")

    async def test_cancel_review(self):
        await self.check_stage("review")

    async def test_cancel_author_response(self):
        await self.check_stage("response")

    async def test_cancel_aggregation(self):
        await self.check_stage("aggregation")


@unittest.skipUnless(os.environ.get("RUN_MYSQL_CONCURRENCY") == "1", "Set RUN_MYSQL_CONCURRENCY=1 for isolated MySQL")
class MySQLLifecycleMatrixTests(LifecycleMatrixTests):
    mysql = True
