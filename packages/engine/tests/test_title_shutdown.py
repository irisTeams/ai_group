"""Stop title providers promptly without interrupting SQLite reservations or final writes."""
import asyncio
import unittest
from unittest.mock import patch

from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy import select

from app.models.orm import Session
from app.models.research import ResearchRun
from app.models.run_budget import RunUsage
from app.models.session_title import SessionTitleJob
from app.services.discussion.budget import RunBudget
from app.services.sessions.titles import SessionTitleTasks
from tests import test_runs as fixtures


class TitleShutdownTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.RunReliabilityTests.asyncSetUp
    asyncTearDown = fixtures.RunReliabilityTests.asyncTearDown

    async def title_context(self):
        receipt, tasks = await fixtures.RunReliabilityTests.start(self)
        async with self.factory() as db:
            run = await db.get(ResearchRun, receipt["run_id"])
            budget = RunBudget(self.factory, run.id, run.options, mode="single")
        return tasks.tasks[0].kwargs["runtime"].model("one"), budget

    async def verify_finished(self, status, title=None):
        self.assertNotIn("session", SessionTitleTasks._tasks)
        self.assertNotIn("session", SessionTitleTasks._tokens)
        async with self.factory() as db:
            rows = list((await db.scalars(select(RunUsage).where(RunUsage.phase == "session_title"))).all())
            self.assertEqual([row.status for row in rows], [status])
            self.assertIsNotNone(rows[0].finished_at)
            self.assertEqual((await db.get(SessionTitleJob, "session")).status, "complete" if title else "failed")
            self.assertEqual((await db.get(Session, "session")).title, title or "新讨论")

    async def test_shutdown_during_settlement_does_not_interrupt_the_write(self):
        model, budget = await self.title_context()
        entered, release, settled = asyncio.Event(), asyncio.Event(), asyncio.Event()
        settle = budget.settle

        async def gated_settle(*args, **kwargs):
            entered.set()
            await release.wait()
            await settle(*args, **kwargs)
            settled.set()

        client = ReplayChatCompletionClient(["课程预算计划"])
        with patch.object(budget, "settle", side_effect=gated_settle), \
             patch("app.services.sessions.titles.create_model_client", return_value=client):
            SessionTitleTasks.start("session", model, budget=budget)
            await asyncio.wait_for(entered.wait(), 3)
            shutdown = asyncio.create_task(SessionTitleTasks.shutdown())
            await asyncio.sleep(0)
            self.assertFalse(shutdown.done())
            release.set()
            await asyncio.wait_for(shutdown, 3)
        self.assertTrue(settled.is_set())
        self.assertEqual(len(client.create_calls), 1)
        await self.verify_finished("complete", "课程预算计划")

    async def test_shutdown_before_dispatch_records_cancelled_reservation_with_no_network_call(self):
        model, budget = await self.title_context()
        entered, release = asyncio.Event(), asyncio.Event()
        reserve = budget.reserve

        async def gated_reserve(*args, **kwargs):
            reservation = await reserve(*args, **kwargs)
            entered.set()
            await release.wait()
            return reservation

        client = ReplayChatCompletionClient(["不应调用"])
        with patch.object(budget, "reserve", side_effect=gated_reserve), \
             patch("app.services.sessions.titles.create_model_client", return_value=client):
            SessionTitleTasks.start("session", model, budget=budget)
            await asyncio.wait_for(entered.wait(), 3)
            shutdown = asyncio.create_task(SessionTitleTasks.shutdown())
            await asyncio.sleep(0)
            release.set()
            await asyncio.wait_for(shutdown, 3)
        self.assertEqual(len(client.create_calls), 0)
        await self.verify_finished("cancelled")

    async def test_shutdown_and_duplicate_stop_wait_for_one_http_cleanup(self):
        model, budget = await self.title_context()
        waiting, closing, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        closed = []

        class Pending(ReplayChatCompletionClient):
            async def create(self, *args, **kwargs):
                waiting.set()
                await asyncio.Event().wait()

            async def close(self):
                closing.set()
                await release.wait()
                closed.append(True)

        with patch("app.services.sessions.titles.create_model_client", return_value=Pending([])) as factory:
            SessionTitleTasks.start("session", model, budget=budget)
            await asyncio.wait_for(waiting.wait(), 3)
            first = asyncio.create_task(SessionTitleTasks.cancel("session", budget.run_id))
            await asyncio.wait_for(closing.wait(), 3)
            shutdown = asyncio.create_task(SessionTitleTasks.shutdown())
            second = asyncio.create_task(SessionTitleTasks.cancel("session", budget.run_id))
            await asyncio.sleep(0)
            self.assertFalse(any(task.done() for task in (first, second, shutdown)))
            release.set()
            await asyncio.wait_for(asyncio.gather(first, second, shutdown), 3)
        factory.assert_called_once()
        self.assertEqual(closed, [True])
        await self.verify_finished("cancelled")
