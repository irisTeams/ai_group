"""Run configuration races and finalization faults against an isolated database."""
import asyncio
import json
import unittest
from dataclasses import FrozenInstanceError
from unittest.mock import patch
from uuid import uuid4

from autogen_ext.models.replay import ReplayChatCompletionClient
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.orm import ModelConfig, ModelProvider, Session, SessionMessage
from app.models.research import ResearchRun, RunEvent, SearchConfig
from app.routers.discussion_cancel import CancelRequest, cancel_discussion
from app.repositories.models import get_model_config
from app.services.discussion.runtime_config import RuntimeConfig
from app.services.discussion.chat_runtime import ChatRuntime
from app.services.discussion.finalization import Completion, RunFinalizer
from app.services.discussion.stream_hub import StreamHub, stream_events
from app.services.web_search.research import IndependentResearch
from app.models.web_search import DEEPSEEK_BASE, PUBLIC_ENDPOINTS, WebResult
from tests import test_runs as fixtures


class RecordingClient(ReplayChatCompletionClient):
    def __init__(self, search=False):
        replies = ['{"queries":["budget evidence"]}'] if search else []
        super().__init__(replies + ["Independent proposal", "Evidence review", "Final answer"])
        self.closed = 0

    async def close(self):
        self.closed += 1
        await super().close()


class RuntimeCompletionTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    start = fixtures.RunReliabilityTests.start
    finish = fixtures.RunReliabilityTests.finish

    async def asyncSetUp(self):
        await fixtures.RunReliabilityTests.asyncSetUp(self)
        self.retry_patch = patch.object(RunFinalizer, "retry_interval", .02)
        self.retry_patch.start()

    async def asyncTearDown(self):
        await RunFinalizer.shutdown()
        self.retry_patch.stop()
        await fixtures.RunReliabilityTests.asyncTearDown(self)

    async def test_discussion_keeps_accepted_models_and_search_settings(self):
        async with self.factory() as db:
            db.add(SearchConfig(id="default", provider="deepseek", api_base=DEEPSEEK_BASE,
                                api_key="search-original-secret", enabled=True, max_queries_per_model=1))
            (await db.get(Session, "session")).chief_judge_id = "two"
            await db.commit()
        accepted, tasks = await self.start(uuid4(), mode="discussion", web_search=True)
        runtime = tasks.tasks[0].args[-1]
        with self.assertRaises(FrozenInstanceError):
            runtime.models[0].api_key = "changed"
        async with self.factory() as db:
            for mid in ("one", "two"):
                model = await db.get(ModelConfig, mid)
                model.name, model.api_key, model.model_name = "Changed", "new-secret", "new-model"
                model.enabled, model.context_window = False, 1024
            provider = await db.get(ModelProvider, "provider")
            provider.name, provider.api_base = "ChangedProvider", "https://changed.example/v1"
            search = await db.get(SearchConfig, "default")
            search.api_key, search.enabled, search.max_queries_per_model = "new-search-key", False, 9
            (await db.get(Session, "session")).chief_judge_id = "one"
            await db.commit()
        captured, connections, clients = [], [], []

        def model_client(model):
            captured.append(model)
            client = RecordingClient(search=True)
            clients.append(client)
            return client

        async def search(connection, query):
            connections.append(connection)
            if connection.provider != "deepseek":
                return []
            return [WebResult(title="Budget", url="https://example.com/budget", excerpt="Evidence")]

        with patch("app.services.discussion.debate_service.create_model_client", side_effect=model_client), \
             patch("app.services.discussion.debate_service.IndependentResearch",
                   side_effect=lambda factory: IndependentResearch(factory, search)):
            await tasks()
        self.assertEqual([m.id for m in captured], ["one", "two"])
        self.assertTrue(all(m.api_key == "fixture" and m.context_window == 32768 and m.enabled for m in captured))
        self.assertTrue(all(m.provider.name == "Mock" and m.model_name == m.id for m in captured))
        fallback = [c for c in connections if c.provider == "deepseek"]
        anonymous = [c for c in connections if c.provider != "deepseek"]
        self.assertEqual(len(anonymous), 2 * len(PUBLIC_ENDPOINTS))
        self.assertTrue(all(not c.api_key for c in anonymous))
        self.assertEqual([c.api_key for c in fallback], ["search-original-secret"] * 2)
        self.assertEqual(runtime.search.max_queries_per_model, 1)
        self.assertEqual([client.closed for client in clients], [1, 1])
        async with self.factory() as db:
            run = await db.get(ResearchRun, accepted["run_id"])
            self.assertEqual(run.status, "done")
            self.assertEqual(run.options["configuration"]["chief_id"], "two")
            answer = await db.scalar(select(SessionMessage).where(SessionMessage.session_id == run.session_id,
                SessionMessage.phase == "aggregation"))
            self.assertEqual((answer.model_id, answer.content), ("two", "Final answer"))
            audit = json.dumps(run.options)
            events = (await db.scalars(select(RunEvent).where(RunEvent.run_id == run.id))).all()
            audit += json.dumps([event.payload for event in events])
            for secret in ("fixture", "search-original-secret", "new-secret", "api_key"):
                self.assertNotIn(secret, audit)

    async def test_legacy_endpoint_credentials_are_not_in_audit_or_repr(self):
        async with self.factory() as db:
            model = await db.get(ModelConfig, "one")
            model.api_base = "https://user:password@example.com/private-token/v1?key=url-secret"
            await db.commit()
            runtime = RuntimeConfig.capture([await get_model_config(db, "one")])
        with self.assertRaises(HTTPException) as blocked:
            await self.start(uuid4())
        self.assertEqual(blocked.exception.status_code, 400)
        async with self.factory() as db:
            self.assertIsNone(await db.scalar(select(ResearchRun)))
        audit = json.dumps(runtime.audit()) + repr(runtime) + str(blocked.exception.detail)
        for secret in ("password", "private-token", "url-secret", "fixture"):
            self.assertNotIn(secret, audit)
        self.assertEqual(runtime.audit()["models"][0]["origin"], "https://example.com")

    async def test_single_model_uses_snapshot_after_disable(self):
        accepted, tasks = await self.start(uuid4())
        async with self.factory() as db:
            model = await db.get(ModelConfig, "one")
            model.api_key, model.enabled = "changed", False
            await db.commit()
        client = RecordingClient()
        with patch("app.routers.single_chat.create_model_client", return_value=client) as constructor:
            await tasks()
        self.assertEqual(constructor.call_args.args[0].api_key, "fixture")
        self.assertTrue(constructor.call_args.args[0].enabled)
        self.assertTrue(client.closed)
        async with self.factory() as db:
            self.assertEqual((await db.get(ResearchRun, accepted["run_id"])).status, "done")

    async def test_terminal_commit_fault_retries_without_repeating_model(self):
        await self._commit_fault(after_commit=False)

    async def test_lost_terminal_commit_acknowledgment_is_idempotent(self):
        await self._commit_fault(after_commit=True)

    async def _commit_fault(self, after_commit):
        accepted, tasks = await self.start(uuid4())
        failed = asyncio.Event()
        healed = asyncio.Event()

        class FaultSession(AsyncSession):
            async def commit(db):
                is_terminal = any(isinstance(item, RunEvent) and item.payload.get("type") == "done" for item in db.new)
                if is_terminal and not healed.is_set():
                    if after_commit:
                        await super(FaultSession, db).commit()
                    failed.set()
                    raise OperationalError("SECRET SQL", {}, Exception("SECRET credentials"))
                return await super(FaultSession, db).commit()

        fault_factory = async_sessionmaker(self.engine, class_=FaultSession, expire_on_commit=False)
        client = RecordingClient()
        with patch("app.core.database.AsyncSessionLocal", fault_factory), \
             patch("app.routers.single_chat.create_model_client", return_value=client) as constructor, \
             self.assertLogs("app.services.discussion.finalization", level="WARNING") as logs:
            await tasks()
            self.assertTrue(failed.is_set())
            self.assertTrue(client.closed)
            self.assertNotIn(("session", accepted["run_id"]), ChatRuntime._tokens)
            self.assertIn(accepted["run_id"], RunFinalizer._pending)
            async with self.factory() as db:
                self.assertEqual((await db.get(Session, "session")).is_discussing, not after_commit)
            healed.set()
            await asyncio.wait_for(asyncio.shield(RunFinalizer._task), 5)
            constructor.assert_called_once()
        self.assertNotIn("SECRET", " ".join(logs.output))
        await self._assert_terminal(accepted["run_id"], "done")

    async def _assert_terminal(self, run_id, status):
        async with self.factory() as db:
            run = await db.get(ResearchRun, run_id)
            self.assertEqual(run.status, status)
            self.assertFalse((await db.get(Session, "session")).is_discussing)
            events = (await db.scalars(select(RunEvent).where(RunEvent.run_id == run_id))).all()
            terminal = [event for event in events if event.payload.get("type") in ("done", "cancel")]
            self.assertEqual(len(terminal), 1)
        self.assertTrue(StreamHub.is_closed("session"))
        events = [event async for event in stream_events("session")]
        self.assertEqual(events[-1]["status"], status)

    async def test_broadcast_failure_retries_saved_terminal_without_duplicate(self):
        accepted, tasks = await self.start(uuid4())
        original = StreamHub.publish_saved_terminal
        attempts = 0

        def publish(session_id, event):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("transport disconnected")
            return original(session_id, event)

        client = RecordingClient()
        with patch("app.routers.single_chat.create_model_client", return_value=client), \
             patch.object(StreamHub, "publish_saved_terminal", side_effect=publish):
            await tasks()
            await asyncio.wait_for(asyncio.shield(RunFinalizer._task), 5)
        self.assertTrue(client.closed)
        self.assertEqual(attempts, 2)
        await self._assert_terminal(accepted["run_id"], "done")

    async def test_cancel_preserves_partial_text_and_terminal_event_in_one_commit(self):
        accepted, _ = await self.start(uuid4())
        run_id = accepted["run_id"]
        async with self.factory() as db:
            db.add(SessionMessage(id="partial", session_id="session", type="ai", model_id="one", phase="chat", round=1,
                                  content="", metadata_={"run_id": run_id, "status": "streaming"}))
            await db.commit()
            await cancel_discussion("session", CancelRequest(run_id=run_id), db)
        await RunFinalizer.submit(Completion("session", run_id, "done", partial_messages={"partial": "Unfinished fact"}))
        async with self.factory() as db:
            message = await db.get(SessionMessage, "partial")
            self.assertEqual(message.content, "Unfinished fact")
            self.assertEqual(message.metadata_["status"], "cancelled")
        await self._assert_terminal(run_id, "cancelled")

    async def test_discussion_closes_every_client_when_event_storage_fails(self):
        accepted, tasks = await self.start(uuid4(), mode="discussion")
        clients = []
        original = StreamHub.put

        def create(model):
            client = RecordingClient()
            clients.append(client)
            return client

        async def put(session_id, event, **kwargs):
            if event["type"] in ("chunk", "error"):
                raise OperationalError("test event insert", {}, Exception("offline"))
            return await original(session_id, event, **kwargs)

        with patch("app.services.discussion.debate_service.create_model_client", side_effect=create), \
             patch.object(StreamHub, "put", side_effect=put):
            await tasks()
        self.assertEqual(len(clients), 2)
        self.assertEqual([client.closed for client in clients], [1, 1])
        await self._assert_terminal(accepted["run_id"], "failed")
        async with self.factory() as db:
            messages = (await db.scalars(select(SessionMessage).where(SessionMessage.type == "ai"))).all()
            self.assertTrue(messages)
            self.assertTrue(all(m.metadata_["status"] == "failed" for m in messages))
            self.assertTrue(all("Independent" in m.content for m in messages))

    async def test_hanging_client_close_is_bounded_and_does_not_hold_session(self):
        from app.services.discussion.finalization import close_resource
        accepted, tasks = await self.start(uuid4())
        close_cancelled = asyncio.Event()

        class HangingClose(RecordingClient):
            async def close(self):
                try:
                    await asyncio.Event().wait()
                finally:
                    close_cancelled.set()

        async def bounded_close(client):
            await close_resource(client, timeout=.02)

        with patch("app.routers.single_chat.create_model_client", return_value=HangingClose()), \
             patch("app.routers.single_chat.close_resource", side_effect=bounded_close):
            await asyncio.wait_for(tasks(), 5)
        self.assertTrue(close_cancelled.is_set())
        await self._assert_terminal(accepted["run_id"], "done")

    async def test_stale_finalizer_cannot_release_or_close_next_run(self):
        first, _ = await self.start(uuid4())
        await RunFinalizer.submit(Completion("session", first["run_id"], "done"))
        second, _ = await self.start(uuid4())
        await RunFinalizer.submit(Completion("session", first["run_id"], "failed"))
        async with self.factory() as db:
            self.assertTrue((await db.get(Session, "session")).is_discussing)
            self.assertEqual((await db.get(ResearchRun, second["run_id"])).status, "queued")
            self.assertEqual((await db.get(ResearchRun, first["run_id"])).status, "done")
        self.assertFalse(StreamHub.is_closed("session"))
