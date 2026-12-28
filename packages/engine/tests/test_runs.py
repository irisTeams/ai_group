"""Run receipts, cancellation ownership and durable replay; no paid API calls.

RUN_MYSQL_CONCURRENCY=1 additionally exercises the real MySQL row locks in a
fresh, random test schema on the configured server. Only that schema is dropped.
"""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from autogen_core import CancellationToken
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import event, func, select
from tests.mysql_schema import isolated_mysql
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base
from app.main import create_app  # Register all model tables before create_all.
from app.models.orm import ModelConfig, ModelProvider, Session, SessionMessage
from app.models.memory import MemorySettings
from app.models.research import ResearchRun, RunEvent, RunRequest
from app.routers.discussion import DiscussionRequest, start_discussion
from app.routers.discussion_cancel import CancelRequest, cancel_discussion
from app.routers.message_edits import EditMessageRequest, edit_and_resend
from app.routers.sessions import api_delete_session
from app.routers.single_chat import SingleChatRequest, send_single_chat, _run_single_chat_background
from app.services.discussion.chat_runtime import ChatRuntime
from app.services.discussion.debate_service import DiscussionService
from app.services.discussion.runs import finish_run, recover_interrupted_runs
from app.services.discussion.stream_hub import StreamHub, stream_events
from app.services.sessions.titles import SessionTitleTasks
from autogen_ext.models.replay import ReplayChatCompletionClient


class RunReliabilityTests(unittest.IsolatedAsyncioTestCase):
    mysql = False

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        if self.mysql:
            self.engine = await self.enterAsyncContext(isolated_mysql())
            self.schema = self.engine.url.database
        else:
            self.engine = create_async_engine("sqlite+aiosqlite:///" + Path(self.tmp.name, "runs.db").as_posix())
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as db:
            await db.run_sync(Base.metadata.create_all)
        async with self.factory() as db:
            # These lifecycle/budget fixtures isolate core calls. Automatic memory
            # is covered with a separate replay provider in test_memory.
            db.add(MemorySettings(id="default", suggest_after_run=False))
            db.add(ModelProvider(id="provider", name="Mock", api_base="http://127.0.0.1:1/v1"))
            await db.flush()
            for name in ("one", "two"):
                db.add(ModelConfig(id=name, name=name, model_name=name, provider_id="provider", api_key="fixture", context_window=32768))
            db.add(Session(id="session", model_ids=["one", "two"]))
            await db.commit()
        self.factory_patch = patch("app.core.database.AsyncSessionLocal", self.factory)
        self.factory_patch.start()
        self.title_client_patch = patch("app.services.sessions.titles.create_model_client",
                                        side_effect=lambda model: ReplayChatCompletionClient(["学习计划安排"]))
        self.title_client_patch.start()

    async def asyncTearDown(self):
        await SessionTitleTasks.shutdown()
        self.title_client_patch.stop()
        self.factory_patch.stop()
        StreamHub.remove_session("session")
        for key in list(ChatRuntime._tokens):
            if key[0] == "session": ChatRuntime._tokens.pop(key)
        for key in list(DiscussionService._cancelled_sessions):
            if key[0] == "session": DiscussionService._cancelled_sessions.discard(key)
        if not self.mysql:
            await self.engine.dispose()
        self.tmp.cleanup()

    async def start(self, key=None, mode="single", question="安排学习计划", **kwargs):
        tasks = BackgroundTasks()
        async with self.factory() as db:
            try:
                if mode == "single":
                    result = await send_single_chat(SingleChatRequest(session_id="session", model_id="one", message=question, request_id=key, **kwargs), tasks, db)
                else:
                    result = await start_discussion(DiscussionRequest(session_id="session", question=question, request_id=key, **kwargs), tasks, db)
                await db.commit()
                return result, tasks
            except BaseException:
                await db.rollback()
                raise

    async def finish(self, run_id, status="done"):
        async with self.factory() as db:
            result = await finish_run(db, run_id, status)
            await db.commit()
            return result

    async def test_receipt_replays_after_finish_and_config_changes(self):
        key = uuid4()
        first, tasks = await self.start(key)
        retry, duplicate_tasks = await self.start(key)
        self.assertEqual(first, retry)
        self.assertEqual(len(tasks.tasks), 1)
        self.assertEqual(len(duplicate_tasks.tasks), 0)
        await self.finish(first["run_id"])
        async with self.factory() as db:
            (await db.get(ModelConfig, "one")).enabled = False
            await db.commit()
        retry, duplicate_tasks = await self.start(key)
        self.assertEqual(first, retry)
        self.assertEqual(len(duplicate_tasks.tasks), 0)
        async with self.factory() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(ResearchRun)), 1)
            self.assertEqual(await db.scalar(select(func.count()).select_from(RunRequest)), 1)
            self.assertEqual(await db.scalar(select(func.count()).select_from(SessionMessage)), 1)

    async def test_key_reuse_with_changed_payload_or_mode_is_rejected(self):
        key = uuid4()
        await self.start(key)
        for kwargs in ({"question": "其他问题"}, {"mode": "discussion"}):
            with self.assertRaises(HTTPException) as caught:
                await self.start(key, **kwargs)
            self.assertEqual(caught.exception.status_code, 409)
        with self.assertRaises(HTTPException) as caught:
            await self.start(uuid4())
        self.assertEqual(caught.exception.status_code, 409)

    async def test_concurrent_edit_retries_share_one_receipt_and_one_worker(self):
        old, _ = await self.start(mode="discussion", chief_judge_id="two")
        await self.finish(old["run_id"])
        if not self.mysql:
            # Apply the desktop locking-read policy to this independent SQLite fixture.
            @event.listens_for(self.engine.sync_engine, "before_execute")
            def lock_writer(conn, clause, multiparams, params, options):
                if getattr(clause, "_for_update_arg", None) is not None and not conn.connection.driver_connection.in_transaction:
                    conn.exec_driver_sql("BEGIN IMMEDIATE")

        request = EditMessageRequest(content="补充一条新条件", request_id=uuid4())

        async def retry():
            tasks = BackgroundTasks()
            async with self.factory() as db:
                receipt = await edit_and_resend("session", old["user_msg"]["id"], request, tasks, db)
                await db.commit()
                return receipt, len(tasks.tasks)

        results = await asyncio.gather(*(retry() for _ in range(4)))
        self.assertTrue(all(receipt == results[0][0] for receipt, _ in results))
        self.assertEqual(sum(count for _, count in results), 1)
        async with self.factory() as db:
            replacement = await db.get(ResearchRun, results[0][0]["run_id"])
            self.assertEqual(replacement.options["chief_judge_id"], "two")
            self.assertEqual(await db.scalar(select(func.count()).select_from(RunRequest)), 1)
            self.assertEqual(await db.scalar(select(func.count()).select_from(ResearchRun)), 2)

    async def test_discussion_selection_is_atomic_and_not_silently_filtered(self):
        first, _ = await self.start(uuid4(), mode="discussion", model_ids=["two"])
        async with self.factory() as db:
            run = await db.get(ResearchRun, first["run_id"])
            self.assertEqual(run.options["model_ids"], ["two"])
            self.assertEqual((await db.get(Session, "session")).model_ids, ["two"])
        await self.finish(first["run_id"])
        with self.assertRaises(HTTPException) as caught:
            await self.start(uuid4(), mode="discussion", model_ids=["two", "missing"])
        self.assertEqual(caught.exception.status_code, 400)

    async def test_cancel_queued_worker_without_model_call_and_guard_delete(self):
        first, tasks = await self.start(uuid4())
        async with self.factory() as db:
            await cancel_discussion("session", CancelRequest(run_id=first["run_id"]), db)
        async with self.factory() as db:
            with self.assertRaises(HTTPException) as caught:
                await api_delete_session("session", db)
            self.assertEqual(caught.exception.status_code, 409)
        with patch("app.routers.single_chat.create_model_client") as constructor:
            await tasks()
            constructor.assert_not_called()
        async with self.factory() as db:
            self.assertEqual((await db.get(ResearchRun, first["run_id"])).status, "cancelled")
            self.assertFalse((await db.get(Session, "session")).is_discussing)
        second, _ = await self.start(uuid4())
        async with self.factory() as db:
            with self.assertRaises(HTTPException) as caught:
                await cancel_discussion("session", CancelRequest(run_id=first["run_id"]), db)
            self.assertEqual(caught.exception.status_code, 409)
        self.assertFalse(ChatRuntime.get("session", second["run_id"]).is_cancelled())

    async def test_finish_honors_cancellation_after_worker_read_snapshot(self):
        first, _ = await self.start(uuid4())
        async with self.factory() as worker:
            old = await worker.get(ResearchRun, first["run_id"])
            self.assertEqual(old.status, "queued")
            async with self.factory() as other:
                await cancel_discussion("session", CancelRequest(run_id=first["run_id"]), other)
            await finish_run(worker, first["run_id"], "done")
            await worker.commit()
        async with self.factory() as db:
            self.assertEqual((await db.get(ResearchRun, first["run_id"])).status, "cancelled")

    async def test_old_worker_snapshot_cannot_release_subsequent_run(self):
        first, _ = await self.start(uuid4())
        async with self.factory() as worker:
            await worker.get(ResearchRun, first["run_id"])
            await self.finish(first["run_id"])
            second, _ = await self.start(uuid4())
            self.assertFalse(await finish_run(worker, first["run_id"], "failed"))
            await worker.commit()
        async with self.factory() as db:
            self.assertTrue((await db.get(Session, "session")).is_discussing)
            self.assertEqual((await db.get(ResearchRun, second["run_id"])).status, "queued")

    async def test_old_run_cannot_publish_close_cancel_or_release_new_run(self):
        first, _ = await self.start(uuid4())
        await self.finish(first["run_id"])
        second, _ = await self.start(uuid4())
        self.assertFalse(await StreamHub.put("session", {"type": "done"}, run_id=first["run_id"]))
        StreamHub.close_session("session", run_id=first["run_id"])
        self.assertFalse(StreamHub.is_closed("session"))
        ChatRuntime.cancel("session", first["run_id"])
        ChatRuntime.finish("session", first["run_id"])
        self.assertFalse(ChatRuntime.get("session", second["run_id"]).is_cancelled())
        # Simulate a late cleanup from an old, interrupted worker.
        async with self.factory() as db:
            (await db.get(ResearchRun, first["run_id"])).status = "running"
            await db.commit()
        self.assertFalse(await self.finish(first["run_id"], "cancelled"))
        async with self.factory() as db:
            session = await db.get(Session, "session")
            self.assertTrue(session.is_discussing)
            self.assertEqual(session.phase, "chat")

    async def test_restart_replay_keeps_failed_and_interrupted_status(self):
        first, _ = await self.start(uuid4())
        async with self.factory() as db:
            await recover_interrupted_runs(db)
        StreamHub.remove_session("session")
        async with self.factory() as db:
            await StreamHub.restore_session(db, "session", False)
        events = [event async for event in stream_events("session")]
        self.assertEqual(events[-1]["status"], "interrupted")
        second, _ = await self.start(uuid4())
        await self.finish(second["run_id"], "failed")
        StreamHub.remove_session("session")
        async with self.factory() as db:
            await StreamHub.restore_session(db, "session", False)
        events = [event async for event in stream_events("session")]
        self.assertEqual(events[-1]["status"], "failed")
        invalid = [event async for event in stream_events("session", first["run_id"] + ":20")]
        self.assertEqual(invalid, [{"type": "resync"}])

    async def test_restart_recovers_partial_message_from_last_durable_chunk(self):
        first, _ = await self.start(uuid4())
        run_id = first["run_id"]
        async with self.factory() as db:
            db.add(SessionMessage(id="partial", session_id="session", round=first["round"],
                                  type="ai", content="", phase="chat", model_id="one",
                                  metadata_={"run_id": run_id, "status": "streaming"}))
            await db.commit()
        await StreamHub.put("session", {"type": "chunk", "msg_id": "partial", "content": "已生成并保存的部分答案"}, run_id=run_id)
        async with self.factory() as db:
            await recover_interrupted_runs(db)
        async with self.factory() as db:
            message = await db.get(SessionMessage, "partial")
            self.assertEqual(message.content, "已生成并保存的部分答案")
            self.assertEqual(message.metadata_["status"], "interrupted")
            run = await db.get(ResearchRun, run_id)
            self.assertEqual(run.stats["recovered_messages"], 1)
            terminal = await db.scalar(select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.sequence.desc()).limit(1))
            self.assertEqual(terminal.payload["status"], "interrupted")

    async def test_replay_reads_multiple_pages_and_honors_cursor(self):
        first, _ = await self.start(uuid4())
        run_id = first["run_id"]
        async with self.factory() as db:
            for sequence in range(1, 452):
                db.add(RunEvent(run_id=run_id, sequence=sequence, payload={"type": "phase", "sequence": sequence, "run_id": run_id}))
            await db.commit()
        await self.finish(run_id, "partial")
        StreamHub.remove_session("session")
        async with self.factory() as db:
            await StreamHub.restore_session(db, "session", False)
        events = [event async for event in stream_events("session", run_id + ":35")]
        self.assertEqual([event["sequence"] for event in events[:-1]], list(range(36, 452)))
        self.assertEqual(events[-1]["status"], "partial")

    def test_late_discussion_token_registration_inherits_only_its_run_cancel(self):
        DiscussionService.cancel_session("session", "old")
        old, new = CancellationToken(), CancellationToken()
        DiscussionService._register_token("session", old, "old")
        DiscussionService._register_token("session", new, "new")
        self.assertTrue(old.is_cancelled())
        self.assertFalse(new.is_cancelled())
        DiscussionService._unregister_token("session", old, "old")
        DiscussionService._unregister_token("session", new, "new")


@unittest.skipUnless(os.getenv("RUN_MYSQL_CONCURRENCY") == "1", "Opt in to isolated MySQL schema tests")
class MySQLConcurrencyTests(RunReliabilityTests):
    mysql = True

    async def test_simultaneous_same_key_starts_one_worker(self):
        key = uuid4()
        results = await asyncio.gather(*(self.start(key) for _ in range(5)))
        self.assertEqual(len({result[0]["run_id"] for result in results}), 1)
        self.assertEqual(sum(len(result[1].tasks) for result in results), 1)

    async def test_single_and_discussion_compete_for_one_session(self):
        results = await asyncio.gather(self.start(uuid4()), self.start(uuid4(), mode="discussion"), return_exceptions=True)
        self.assertEqual(sum(isinstance(result, tuple) for result in results), 1)
        failures = [result for result in results if isinstance(result, HTTPException)]
        self.assertEqual([error.status_code for error in failures], [409])


if __name__ == "__main__":
    unittest.main()
