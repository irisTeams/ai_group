"""First-question title jobs against an isolated database and replay clients."""
import asyncio
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.orm import ModelConfig, Session, SessionMessage
from app.models.session import SessionUpdate
from app.models.session_title import SessionTitleJob
from app.repositories.session_titles import recover_title_jobs
from app.routers.sessions import api_list_sessions, api_title_updates, api_update_session
from app.routers.discussion_cancel import CancelRequest, cancel_discussion
from app.services.discussion.budget import RunBudget
from app.services.discussion.runtime_config import RuntimeConfig
from app.services.sessions.titles import SessionTitleTasks, clean_title, title_question
from tests import test_runs as fixtures


class SessionTitleTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.RunReliabilityTests.asyncSetUp
    asyncTearDown = fixtures.RunReliabilityTests.asyncTearDown
    start = fixtures.RunReliabilityTests.start
    finish = fixtures.RunReliabilityTests.finish

    async def runtime(self):
        from app.repositories.models import get_model_config
        async with self.factory() as db:
            return RuntimeConfig.capture([await get_model_config(db, "one"), await get_model_config(db, "two")],
                                         chief_id="two")

    async def title_job(self):
        async with self.factory() as db:
            return await db.get(SessionTitleJob, "session")

    async def wait_title(self):
        task = SessionTitleTasks._tasks.get("session")
        if task:
            await asyncio.wait_for(task, 5)

    async def rename(self, title):
        async with self.factory() as db:
            await api_update_session("session", SessionUpdate(title=title), db)
            await db.commit()

    async def test_title_and_status_share_one_snapshot_during_completion(self):
        owner = self

        class FinishAfterRead(AsyncSession):
            completed = False

            async def execute(self, statement, *args, **kwargs):
                result = await super().execute(statement, *args, **kwargs)
                if not self.completed and getattr(statement, "is_select", False) and "FROM sessions" in str(statement):
                    self.completed = True
                    async with owner.factory() as writer:
                        await writer.execute(update(Session).where(Session.id == "session").values(title="学习安排与预算规划"))
                        await writer.execute(update(SessionTitleJob).where(SessionTitleJob.session_id == "session").values(status="complete"))
                        await writer.commit()
                return result

        reader = async_sessionmaker(self.engine, class_=FinishAfterRead, expire_on_commit=False)
        async with self.factory() as db:
            db.add(SessionTitleJob(session_id="session", status="running"))
            await db.commit()
        for endpoint in ("updates", "list"):
            with self.subTest(endpoint=endpoint):
                async with self.factory() as db:
                    await db.execute(update(Session).where(Session.id == "session").values(title="新讨论"))
                    await db.execute(update(SessionTitleJob).where(SessionTitleJob.session_id == "session").values(status="running"))
                    await db.commit()
                async with reader() as db:
                    result = await api_title_updates(["session"], db) if endpoint == "updates" else await api_list_sessions(db)
                    item = result["items"][0]
                    self.assertIn((item["title"], item["title_status"]),
                                  [("新讨论", "running"), ("学习安排与预算规划", "complete")])
                async with self.factory() as db:
                    item = (await api_title_updates(["session"], db))["items"][0]
                    self.assertEqual((item["title"], item["title_status"]), ("学习安排与预算规划", "complete"))

    async def test_first_question_only_uses_frozen_chief_and_persists(self):
        async with self.factory() as db:
            (await db.get(Session, "session")).chief_judge_id = "two"
            await db.commit()
        first, tasks = await self.start(uuid4(), mode="discussion", question="如何规划学习预算？")
        runtime = tasks.tasks[0].args[-1]
        await self.finish(first["run_id"])
        await self.start(uuid4(), mode="discussion", question="另一个完全不同的问题")
        async with self.factory() as db:
            model = await db.get(ModelConfig, "two")
            model.api_key, model.enabled = "changed", False
            await db.commit()
        client = ReplayChatCompletionClient(['“学习预算规划”'])
        with patch("app.services.sessions.titles.create_model_client", return_value=client) as factory:
            await SessionTitleTasks._run("session", runtime.model(runtime.chief_id))
        self.assertEqual(factory.call_args.args[0].id, "two")
        self.assertEqual(factory.call_args.args[0].api_key, "fixture")
        prompt = client.create_calls[0]["messages"][-1].content
        self.assertEqual(json.loads(prompt), {"first_question": "如何规划学习预算？"})
        self.assertEqual((await self.title_job()).question_id, first["user_msg"]["id"])
        async with self.factory() as db:
            self.assertEqual((await db.get(Session, "session")).title, "学习预算规划")
            items = await api_title_updates(["session"], db)
            self.assertEqual(items["items"][0]["title_status"], "complete")
            self.assertEqual((await api_list_sessions(db))["items"][0]["title"], "学习预算规划")

    async def test_duplicate_acceptance_and_duplicate_launch_only_call_once(self):
        key = uuid4()
        first, _ = await self.start(key)
        duplicate, tasks = await self.start(key)
        self.assertEqual(first, duplicate)
        self.assertFalse(tasks.tasks)
        runtime = await self.runtime()
        client = ReplayChatCompletionClient(["学习计划"])
        with patch("app.services.sessions.titles.create_model_client", return_value=client) as factory:
            SessionTitleTasks.start("session", runtime.model("one"))
            SessionTitleTasks.start("session", runtime.model("one"))
            await self.wait_title()
            await SessionTitleTasks._run("session", runtime.model("one"))
        self.assertEqual(factory.call_count, 1)
        self.assertEqual((await self.title_job()).status, "complete")

    async def test_slow_title_does_not_block_chat_completion(self):
        first, tasks = await self.start(uuid4())
        entered, release = asyncio.Event(), asyncio.Event()

        class SlowTitle(ReplayChatCompletionClient):
            async def create(self, *args, **kwargs):
                entered.set()
                await release.wait()
                return await super().create(*args, **kwargs)

        title = SlowTitle(["学习计划"])
        with patch("app.services.sessions.titles.create_model_client", return_value=title), \
             patch("app.routers.single_chat.create_model_client", return_value=ReplayChatCompletionClient(["普通回复"])):
            await asyncio.wait_for(tasks(), 10)
            await asyncio.wait_for(entered.wait(), 2)
            self.assertEqual((await self.title_job()).status, "running")
            async with self.factory() as db:
                self.assertFalse((await db.get(Session, "session")).is_discussing)
            release.set()
            await self.wait_title()
        self.assertEqual((await self.title_job()).status, "complete")

    async def stop(self, run_id):
        async with self.factory() as db:
            await cancel_discussion('session', CancelRequest(run_id=run_id), db)

    async def test_stop_before_worker_starts_cancels_pending_title(self):
        receipt, _ = await self.start(uuid4())
        await self.stop(receipt['run_id'])
        with patch('app.services.sessions.titles.create_model_client') as client:
            await SessionTitleTasks._run('session', (await self.runtime()).model('one'))
        client.assert_not_called()
        self.assertEqual((await self.title_job()).status, 'cancelled')

    async def test_stop_after_main_completion_cancels_owned_title_without_retry(self):
        receipt, tasks = await self.start(uuid4())
        entered, closed = asyncio.Event(), asyncio.Event()

        class PendingTitle(ReplayChatCompletionClient):
            async def create(self, *args, **kwargs):
                entered.set()
                await asyncio.Event().wait()

            async def close(self):
                closed.set()

        with patch('app.services.sessions.titles.create_model_client', return_value=PendingTitle([])) as client, \
             patch('app.routers.single_chat.create_model_client', return_value=ReplayChatCompletionClient(['正文'])):
            await asyncio.wait_for(tasks(), 10)
            await asyncio.wait_for(entered.wait(), 2)
            await asyncio.wait_for(self.stop(receipt['run_id']), 3)
            self.assertTrue(closed.is_set())
            self.assertEqual(client.call_count, 1)
            self.assertNotIn('session', SessionTitleTasks._tasks)
        self.assertEqual((await self.title_job()).status, 'cancelled')
        async with self.factory() as db:
            self.assertEqual((await db.get(Session, 'session')).title, '新讨论')

    async def test_duplicate_stop_awaits_cleanup_and_stale_run_does_not_cancel(self):
        receipt, _ = await self.start(uuid4())
        entered, cleaning, release, closed = (asyncio.Event() for _ in range(4))

        class PendingTitle(ReplayChatCompletionClient):
            async def create(self, *args, **kwargs):
                entered.set()
                await asyncio.Event().wait()

            async def close(self):
                cleaning.set()
                await release.wait()
                closed.set()

        budget = RunBudget(self.factory, receipt['run_id'], {})
        with patch('app.services.sessions.titles.create_model_client', return_value=PendingTitle([])):
            SessionTitleTasks.start('session', (await self.runtime()).model('one'), budget=budget)
            await asyncio.wait_for(entered.wait(), 3)
            await SessionTitleTasks.cancel('session', str(uuid4()))
            self.assertFalse(cleaning.is_set())
            first = asyncio.create_task(self.stop(receipt['run_id']))
            await asyncio.wait_for(cleaning.wait(), 3)
            second = asyncio.create_task(SessionTitleTasks.cancel('session', receipt['run_id']))
            await asyncio.sleep(.02)
            self.assertFalse(first.done())
            self.assertFalse(second.done())
            release.set()
            await asyncio.wait_for(asyncio.gather(first, second), 3)
            self.assertTrue(closed.is_set())
        self.assertEqual((await self.title_job()).status, 'cancelled')

    async def test_manual_rename_even_to_default_wins_over_late_result(self):
        await self.start(uuid4())
        runtime = await self.runtime()
        entered, release = asyncio.Event(), asyncio.Event()

        class SlowTitle(ReplayChatCompletionClient):
            async def create(self, *args, **kwargs):
                entered.set()
                await release.wait()
                return await super().create(*args, **kwargs)

        with patch("app.services.sessions.titles.create_model_client", return_value=SlowTitle(["自动标题"])):
            SessionTitleTasks.start("session", runtime.model("one"))
            await asyncio.wait_for(entered.wait(), 3)
            await self.rename("我自己的标题")
            await self.rename("新讨论")
            release.set()
            await self.wait_title()
        async with self.factory() as db:
            self.assertEqual((await db.get(Session, "session")).title, "新讨论")
        self.assertEqual((await self.title_job()).status, "manual")

    async def test_manual_name_before_send_skips_job(self):
        await self.rename("新讨论")
        await self.start(uuid4())
        self.assertEqual((await self.title_job()).status, "manual")
        with patch("app.services.sessions.titles.create_model_client") as factory:
            await SessionTitleTasks._run("session", (await self.runtime()).model("one"))
        factory.assert_not_called()

    async def test_invalid_title_retries_once_and_closes_clients(self):
        await self.start(uuid4())
        clients = [ReplayChatCompletionClient([""]), ReplayChatCompletionClient(["标题：学习规划"])]
        with patch("app.services.sessions.titles.create_model_client", side_effect=clients), \
             patch.object(SessionTitleTasks, "retry_delay", .001):
            await SessionTitleTasks._run("session", (await self.runtime()).model("one"))
        job = await self.title_job()
        self.assertEqual((job.status, job.attempts), ("complete", 2))

    async def test_timeout_is_bounded_and_does_not_replace_default(self):
        await self.start(uuid4())
        closed = []

        class NeverTitle(ReplayChatCompletionClient):
            async def create(self, *args, **kwargs):
                await asyncio.Event().wait()

            async def close(self):
                closed.append(True)

        with patch("app.services.sessions.titles.create_model_client", side_effect=lambda model: NeverTitle([])), \
             patch.object(SessionTitleTasks, "timeout_seconds", .02), \
             patch.object(SessionTitleTasks, "retry_delay", .001):
            await asyncio.wait_for(SessionTitleTasks._run("session", (await self.runtime()).model("one")), 3)
        self.assertEqual(len(closed), 2)
        self.assertEqual((await self.title_job()).status, "failed")
        async with self.factory() as db:
            self.assertEqual((await db.get(Session, "session")).title, "新讨论")

    async def test_missing_first_question_and_restart_settle_without_api_call(self):
        accepted, _ = await self.start(uuid4())
        async with self.factory() as db:
            await db.execute(delete(SessionMessage).where(SessionMessage.id == accepted["user_msg"]["id"]))
            await db.commit()
        with patch("app.services.sessions.titles.create_model_client") as factory:
            await SessionTitleTasks._run("session", (await self.runtime()).model("one"))
        factory.assert_not_called()
        self.assertEqual((await self.title_job()).status, "failed")
        async with self.factory() as db:
            (await db.get(SessionTitleJob, "session")).status = "pending"
            await db.commit()
            await recover_title_jobs(db)
        self.assertEqual((await self.title_job()).status, "failed")

    async def test_unclaimed_worker_cannot_fail_another_workers_job(self):
        await self.start(uuid4())
        async with self.factory() as db:
            (await db.get(SessionTitleJob, "session")).status = "running"
            await db.commit()
        await SessionTitleTasks._run("session", (await self.runtime()).model("one"))
        self.assertEqual((await self.title_job()).status, "running")

    def test_title_cleaning_and_input_bound(self):
        self.assertEqual(clean_title('<think>推理</think>\n**学习规划**'), "学习规划")
        self.assertLessEqual(len(clean_title("长标题" * 30)), 32)
        self.assertLess(len(title_question("问题" * 10000, 4096)), 10000)
        for value in ("", [], "<think>unfinished", "新讨论"):
            with self.assertRaises(ValueError):
                clean_title(value)
