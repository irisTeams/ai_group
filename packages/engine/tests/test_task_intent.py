"""Task entry intent reaches actual model inputs and cannot bypass project scope."""
import unittest
from unittest.mock import patch
from uuid import uuid4

from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy import func, select

import test_memory as fixtures
from app.models.memory import ProjectSession
from app.models.orm import ModelConfig, Session, SessionMessage
from app.models.research import ResearchRun


class TaskIntentTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.MemoryIntegrationTests.asyncSetUp
    asyncTearDown = fixtures.MemoryIntegrationTests.asyncTearDown

    async def test_planning_requires_project_and_enabled_memory_before_any_model_call(self):
        async with self.factory() as db:
            db.add(Session(id="independent", model_ids=["model"]))
            await db.commit()
        with patch("app.routers.single_chat.create_model_client") as factory:
            missing = await self.client.post("/api/chat/send", json={
                "session_id": "independent", "model_id": "model", "message": "计划", "task_intent": "planning"})
            self.assertEqual(missing.status_code, 400)
            async with self.factory() as db:
                link = await db.get(ProjectSession, "new")
                link.use_memory = False
                await db.commit()
            disabled = await self.client.post("/api/chat/send", json={
                "session_id": "new", "model_id": "model", "message": "计划", "task_intent": "planning"})
            self.assertEqual(disabled.status_code, 400)
            factory.assert_not_called()
        async with self.factory() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(ResearchRun)), 0)
            self.assertEqual(await db.scalar(select(func.count()).select_from(SessionMessage)), 0)
            self.assertFalse((await db.get(Session, "new")).is_discussing)

    async def test_single_task_is_frozen_in_run_and_delivered_without_rewriting_user_message(self):
        captured = []

        class Recorder(ReplayChatCompletionClient):
            async def create_stream(self, messages, **kwargs):
                captured.append("\n".join(item.content for item in messages if isinstance(item.content, str)))
                async for item in super().create_stream(messages, **kwargs):
                    yield item

        for intent, expected in (("quick", "快速回答"), ("research", "资料调研"), ("planning", "项目规划")):
            with self.subTest(intent=intent):
                request_id = str(uuid4())
                payload = {"session_id": "new", "model_id": "model", "message": "我的原始问题", "task_intent": intent, "request_id": request_id}
                with patch("app.routers.single_chat.create_model_client", return_value=Recorder(["测试回答"])):
                    response = await self.client.post("/api/chat/send", json=payload)
                    self.assertEqual(response.status_code, 202, response.text)
                    repeated = await self.client.post("/api/chat/send", json=payload)
                self.assertEqual(repeated.json()["run_id"], response.json()["run_id"])
                self.assertIn(expected, captured[-1])
                self.assertEqual(response.json()["user_msg"]["content"], "我的原始问题")
                async with self.factory() as db:
                    run = await db.get(ResearchRun, response.json()["run_id"])
                    self.assertEqual(run.options["task_intent"], intent)
                    self.assertEqual(run.options["prompt_version"], "decision-workspace-v8")
                    self.assertEqual(run.status, "done")
                changed = await self.client.post("/api/chat/send", json={**payload, "task_intent": "research" if intent != "research" else "quick"})
                self.assertEqual(changed.status_code, 409)
        self.assertEqual(len(captured), 3)

    async def test_discussion_task_reaches_proposal_review_and_aggregation(self):
        captured = []
        async with self.factory() as db:
            db.add(ModelConfig(id="model2", name="Second replay", model_name="mock", provider_id="provider", api_key="fake", context_window=32768))
            await db.commit()

        class Recorder(ReplayChatCompletionClient):
            async def create_stream(self, messages, **kwargs):
                captured.append("\n".join(item.content for item in messages if isinstance(item.content, str)))
                async for item in super().create_stream(messages, **kwargs):
                    yield item

        with patch("app.services.discussion.debate_service.create_model_client", side_effect=lambda model: Recorder(["方案", "核对约束", "汇总建议"])):
            response = await self.client.post("/api/discussion/start", json={
                "session_id": "new", "model_ids": ["model", "model2"], "question": "继续这个项目", "task_intent": "planning"})
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(len(captured), 5)
        for prompt in captured:
            self.assertIn("项目规划", prompt)
            self.assertIn("每周最多五小时", prompt)
        async with self.factory() as db:
            run = await db.get(ResearchRun, response.json()["run_id"])
            self.assertEqual(run.options["task_intent"], "planning")
            self.assertEqual(run.context_snapshot["project"]["id"], self.a)
            self.assertEqual(run.status, "done")

    async def test_unknown_intent_rejected_by_both_endpoints(self):
        for path, payload in (("/api/chat/send", {"model_id": "model", "message": "问题"}),
                              ("/api/discussion/start", {"model_ids": ["model"], "question": "问题"})):
            response = await self.client.post(path, json={"session_id": "new", "task_intent": "automatic-actions", **payload})
            self.assertEqual(response.status_code, 422)
