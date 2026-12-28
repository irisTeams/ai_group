"""Memory contracts with replay models and SQLite or an opt-in disposable MySQL schema."""
import json
import os
import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base, get_db
from app.main import create_app
from app.models.memory import MemoryInput, MemoryItem, ProjectInput, ProjectSession, RecordVersion, utcnow
from app.models.orm import ModelConfig, ModelProvider, Session, SessionMessage
from app.models.research import EvidenceItem, ResearchRun
from app.repositories.memory import save_memory, save_project
from app.repositories.memory_history import expand_history_exclusions
from app.services.discussion.input_context import ContextLimitError, fit_input
from app.services.discussion.runs import claim_run, finish_run
from app.services.discussion.stream_hub import StreamHub
from app.services.sessions.titles import SessionTitleTasks
from app.services.projects.context import build_context_snapshot, context_prompt, recall_project_history


class MemoryIntegrationTests(unittest.IsolatedAsyncioTestCase):
    mysql = False

    async def asyncSetUp(self):
        if self.mysql:
            from tests.mysql_schema import isolated_mysql
            self.engine = await self.enterAsyncContext(isolated_mysql())
            self.url = self.engine.url
        else:
            folder = self.enterContext(tempfile.TemporaryDirectory())
            self.url = "sqlite+aiosqlite:///" + Path(folder, "memory.db").as_posix()
            self.engine = create_async_engine(self.url)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with self.factory() as db:
            a = await save_project(db, ProjectInput(name="Study plan", profile={"goal": "完成课程", "constraints": "每周最多五小时"}))
            b = await save_project(db, ProjectInput(name="Other project"))
            self.a, self.b = a.id, b.id
            db.add(ModelProvider(id="provider", name="Local mock", api_base="http://127.0.0.1:1/v1"))
            await db.flush()
            db.add(ModelConfig(id="model", name="Replay", model_name="mock", provider_id="provider", api_key="fake", context_window=32768))
            for session_id, project_id in (("old", self.a), ("new", self.a), ("other", self.b)):
                db.add(Session(id=session_id, model_ids=["model"]))
                await db.flush()
                db.add(ProjectSession(session_id=session_id, project_id=project_id))
            await db.commit()
        self.patch = patch("app.core.database.AsyncSessionLocal", self.factory)
        self.patch.start()
        self.enterContext(patch("app.services.projects.memory_candidates.create_model_client",
                                side_effect=lambda model: ReplayChatCompletionClient(['{"memories":[]}'])))
        self.enterContext(patch("app.services.sessions.titles.create_model_client",
                                side_effect=lambda model: ReplayChatCompletionClient(["学习计划"])))
        app = create_app()

        async def database():
            async with self.factory() as db:
                try:
                    yield db
                    await db.commit()
                except BaseException:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_db] = database
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test")

    async def asyncTearDown(self):
        await SessionTitleTasks.shutdown()
        self.patch.stop()
        await self.client.aclose()
        for session_id in ("old", "new", "other"):
            StreamHub.remove_session(session_id)
        await self.engine.dispose()

    async def add_message(self, message_id="source", session_id="old", content="学习预算固定为 7300 元，不可提高。", role="user", round_no=1):
        async with self.factory() as db:
            db.add(SessionMessage(id=message_id, session_id=session_id, type=role, content=content, round=round_no))
            session = await db.get(Session, session_id)
            session.message_count += 1
            await db.commit()

    async def create_memory(self, **kwargs):
        payload = {"scope_key": self.a, "topic": "预算", "content": "预算为 7300 元", **kwargs}
        response = await self.client.post("/api/memory/items", json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    async def snapshot(self, session_id="new", **options):
        async with self.factory() as db:
            result = await build_context_snapshot(db, session_id, "学习预算如何安排", {"model_ids": ["model"], **options})
            await db.commit()
            return result

    async def chat(self, session_id, question, answer="收到"):
        captured = []

        class Recorder(ReplayChatCompletionClient):
            async def create_stream(self, messages, **kwargs):
                captured.append("\n".join(message.content for message in messages if isinstance(message.content, str)))
                async for item in super().create_stream(messages, **kwargs):
                    yield item

        with patch("app.routers.single_chat.create_model_client", return_value=Recorder([answer])):
            response = await self.client.post("/api/chat/send", json={
                "session_id": session_id, "model_id": "model", "message": question})
        self.assertEqual(response.status_code, 202, response.text)
        async with self.factory() as db:
            run = await db.get(ResearchRun, response.json()["run_id"])
            self.assertEqual(run.status, "done", run.error)
        return run, captured[-1]

    async def test_personal_details_are_captured_locally_and_corrected_across_independent_sessions(self):
        sessions = []
        for _ in range(2):
            session = (await self.client.post("/api/sessions/", json={"model_ids": ["model"]})).json()
            self.addCleanup(StreamHub.remove_session, session["id"])
            sessions.append(session["id"])
        with patch("app.services.projects.memory_candidates.create_model_client") as auxiliary:
            saved, _ = await self.chat(sessions[0], "以后请叫我小林。以后请用中文回答。")
            self.assertEqual(saved.stats["memory_saved"], 2)
            recalled, prompt = await self.chat(sessions[1], "怎么称呼我？")
            self.assertIn("以后请叫我小林。", prompt)
            self.assertIn("以后请用中文回答。", prompt)
            self.assertNotIn("memory_extraction", recalled.stats)
            updated, _ = await self.chat(sessions[1], "以后请叫我小白。")
            self.assertEqual(updated.stats["memory_saved"], 1)
            auxiliary.assert_not_called()
        snapshot = await self.snapshot(sessions[0])
        self.assertNotIn("小林", context_prompt(snapshot))
        self.assertIn("小白", context_prompt(snapshot))
        self.assertIn("用中文回答", context_prompt(snapshot))
        self.assertEqual(next(item["version"] for item in snapshot["core_memories"] if item["topic"] == "称呼"), 2)
        self.assertNotIn("source_message", context_prompt(snapshot))
        self.assertNotIn(sessions[1], context_prompt(snapshot))

    async def test_project_overrides_personal_topic_and_cannot_copy_sources_into_personal_scope(self):
        await self.create_memory(scope_key="personal", topic="称呼", content="叫我小林")
        await self.create_memory(topic="称呼", content="在本项目叫我组长")
        snapshot = await self.snapshot()
        self.assertEqual(snapshot["memory_selection"]["shadowed"], 1)
        self.assertIn("组长", context_prompt(snapshot))
        self.assertNotIn("小林", context_prompt(snapshot))
        self.assertIn("小林", context_prompt(await self.snapshot("other")))
        await self.add_message()
        response = await self.client.post("/api/memory/items", json={
            "scope_key": "personal", "source_message_ids": ["source"], "topic": "项目预算", "content": "项目摘录"})
        self.assertEqual(response.status_code, 400)

    async def test_private_turns_stay_out_of_history_and_manual_extraction_after_enabling_memory(self):
        with patch("app.services.projects.memory_candidates.create_model_client") as auxiliary:
            await self.client.put("/api/sessions/old/context", json={"project_id": self.a, "use_memory": False})
            await self.chat("old", "我的学习预算是 2937 元。", "已知学习预算 2937 元。")
            await self.client.put("/api/sessions/old/context", json={"project_id": self.a, "use_memory": True})
            await self.chat("old", "请不要记住。我的学习预算是 4488 元。")
            await self.chat("old", "学习预算 8833 元。我的密码是 fixture-only-placeholder")
            result = await self.client.post("/api/memory/extract", json={"session_id": "old", "model_id": "model"})
            self.assertEqual(result.json(), {"items": []})
            auxiliary.assert_not_called()
        self.assertEqual((await self.snapshot())["history"], [])
        self.assertEqual((await self.snapshot())["core_memories"], [])

    async def test_global_opt_out_overrides_explicit_capture_and_preserves_other_switches(self):
        settings = "/api/memory/settings"
        await self.client.put(settings, json={"suggest_after_run": False, "recall_history": False})
        response = await self.client.put(settings, json={"enabled": False})
        self.assertFalse(response.json()["suggest_after_run"])
        self.assertFalse(response.json()["recall_history"])
        await self.client.put(settings, json={"suggest_after_run": True, "recall_history": True})
        self.assertFalse((await self.client.get(settings)).json()["enabled"])
        await self.create_memory(scope_key="personal", topic="回答语言", content="以后请用中文回答。")
        with patch("app.services.projects.memory_candidates.create_model_client") as auxiliary:
            run, prompt = await self.chat("old", "请记住，我叫小林。", "小林，学习预算已经确定。")
            self.assertNotIn("以后请用中文回答", prompt)
            self.assertFalse(run.context_snapshot["memory_enabled"])
            self.assertFalse(run.context_snapshot["auto_capture_enabled"])
            self.assertEqual(run.context_snapshot["memory_request"], "remember")
            self.assertIn("不会自动保存长期记忆", prompt)
            self.assertNotIn("memory_extraction", run.stats)
            extract = {"session_id": "old", "model_id": "model"}
            self.assertEqual((await self.client.post("/api/memory/extract", json=extract)).status_code, 400)
            await self.client.put(settings, json={"enabled": True})
            result = await self.client.post("/api/memory/extract", json=extract)
            self.assertEqual(result.json(), {"items": []})
            snapshot = await self.snapshot()
            self.assertNotIn("小林", json.dumps(snapshot, ensure_ascii=False))
            self.assertIn("以后请用中文回答", context_prompt(snapshot))
            auxiliary.assert_not_called()

    async def test_chat_cannot_permanently_delete_records_on_its_own(self):
        await self.create_memory(topic="称呼", content="叫我小林")
        with patch("app.services.projects.memory_candidates.create_model_client") as auxiliary:
            run, prompt = await self.chat("old", "请忘记我的称呼。")
            self.assertEqual(run.context_snapshot["memory_request"], "forget")
            self.assertIn("在记忆管理页确认遗忘", prompt)
            self.assertNotIn("memory_extraction", run.stats)
            self.assertEqual(len((await self.snapshot())["core_memories"]), 1)
            auxiliary.assert_not_called()

    async def test_prior_answer_using_personal_name_is_hidden_after_project_override(self):
        await self.create_memory(scope_key="personal", topic="称呼", content="叫我小林")
        await self.chat("old", "请推荐学习预算方案。", "小林，学习预算可以这样安排。")
        await self.create_memory(topic="称呼", content="本项目叫我组长")
        run, prompt = await self.chat("new", "如何安排学习预算？")
        self.assertIn("组长", prompt)
        self.assertNotIn("小林", prompt)
        self.assertIn({"session_id": "old", "round": 1}, run.context_snapshot["excluded_history_rounds"])

    async def test_separate_window_context_updates_preserve_disabled_memory_and_project(self):
        path = "/api/sessions/old/context"
        await self.chat("old", "本轮使用独立的项目资料。")
        off = await self.client.put(path, json={"use_memory": False})
        self.assertEqual(off.status_code, 200)
        self.assertEqual(off.json()["project_id"], self.a)
        updated = await self.client.put(path, json={"recall_history": False})
        self.assertEqual(updated.status_code, 200)
        self.assertFalse(updated.json()["use_memory"])
        self.assertFalse(updated.json()["recall_history"])
        self.assertEqual(updated.json()["project_id"], self.a)
        for target in (None, self.b):
            rejected = await self.client.put(path, json={"use_memory": True, "project_id": target})
            self.assertEqual(rejected.status_code, 409)
        saved = await self.client.put(path, json={})
        self.assertEqual(saved.json(), updated.json())

    async def test_private_turns_can_be_used_in_chat_but_their_paraphrases_cannot_leave_it(self):
        await self.client.put("/api/sessions/old/context", json={"project_id": self.a, "use_memory": False})
        await self.chat("old", "短期安排代号 青松4597", "收到。")
        await self.client.put("/api/sessions/old/context", json={"project_id": self.a, "use_memory": True})
        await self.chat("old", "请不要记住，下一次的代号是 白桦2983。")
        _, original = await self.chat("old", "复述上文。", "学习预算涉及 青松4597 和 白桦2983。")
        self.assertIn("青松4597", original)
        self.assertIn("白桦2983", original)
        run, elsewhere = await self.chat("new", "请概括学习预算")
        self.assertNotIn("青松4597", elsewhere)
        self.assertNotIn("白桦2983", elsewhere)
        self.assertIn({"session_id": "old", "round": 3}, run.context_snapshot["excluded_history_rounds"])
        async with self.factory() as db:
            self.assertEqual(await recall_project_history(db, self.a, "青松4597"), [])

    async def test_document_withdrawal_propagates_through_other_sessions_and_chat_history(self):
        first, _ = await self.chat("old", "旧版课程总费用？", "旧版课程总费用为 7453 元。")
        second, _ = await self.chat("new", "旧版课程总费用？", "课程费用是 7453 元。")
        self.assertEqual(second.context_snapshot["history"][0]["session_id"], "old")
        third, _ = await self.chat("new", "继续", "仍需预留 7453 元。")
        self.assertEqual(third.context_snapshot["history"], [])
        # Simulate a document that was available to the first run, then withdrawn.
        async with self.factory() as db:
            db.add(EvidenceItem(run_id=first.id, kind="document", model_id="shared", title="模拟资料",
                                excerpt="7453 元", content_hash="fixture", locator={"doc_id": "withdrawn"}))
            await db.commit()
        follow, prompt = await self.chat("new", "请继续")
        self.assertNotIn("7453 元", prompt)
        self.assertEqual(follow.context_snapshot["excluded_history_rounds"], [
            {"session_id": "new", "round": 1}, {"session_id": "new", "round": 2},
            {"session_id": "old", "round": 1},
        ])
        self.assertEqual((await self.snapshot("other"))["excluded_history_rounds"], [])

    async def test_cascading_history_stops_at_unrelated_rounds_and_project_boundaries(self):
        async with self.factory() as db:
            for sid, number, prior in (("old", 2, [1]), ("old", 3, []), ("old", 5, [3]),
                                       ("old", 6, [4]), ("new", 2, [1])):
                db.add(SessionMessage(session_id=sid, type="ai", round=number, content="模拟历史",
                    metadata_={"context": {"included_history_rounds": prior}}))
            for source, sid, number in (("old", "new", 1), ("new", "old", 4), ("old", "other", 1)):
                run = ResearchRun(session_id=sid, round=number, question="模拟关联")
                db.add(run)
                await db.flush()
                db.add(EvidenceItem(run_id=run.id, kind="history", model_id="shared", title="模拟引用",
                                    excerpt="模拟内容", content_hash="fixture",
                                    locator={"session_id": source, "round": 2}))
            await db.commit()
            self.assertEqual(await expand_history_exclusions(db, self.a, {("old", 1)}), {
                ("old", 1), ("old", 2), ("new", 1), ("new", 2), ("old", 4), ("old", 6)})
            self.assertEqual(await expand_history_exclusions(db, None, {("old", 1)}, session_id="old"), {
                ("old", 1), ("old", 2)})

    async def test_budget_question_cannot_be_saved_as_a_stable_preference(self):
        question = "本轮校验质疑回应：请核查课程是否满足预算"
        with patch("app.services.projects.memory_candidates.create_model_client") as auxiliary:
            run, _ = await self.chat("old", question)
            auxiliary.assert_not_called()
            self.assertNotIn("memory_extraction", run.stats)
        async with self.factory() as db:
            message = await db.scalar(select(SessionMessage).where(SessionMessage.content == question))
        # A manual extraction retry must also reject an over-eager model.
        self.assertEqual(await self.extract(self.extraction_client(message.id, question, "学习偏好")), [])
        self.assertEqual((await self.snapshot())["core_memories"], [])

    async def test_correcting_a_manual_memory_excludes_answers_to_the_old_version_only(self):
        item = await self.create_memory(scope_key="personal", topic="地址", content="住在南街")
        run, _ = await self.chat("old", "请概括学习预算。", "南街的学习预算如下。")
        response = await self.client.put(f"/api/memory/items/{item['id']}", json={
            "scope_key": "personal", "topic": "地址", "content": "住在北街", "expected_version": 1})
        self.assertEqual(response.status_code, 200, response.text)
        updated, prompt = await self.chat("new", "请概括学习预算。", "北街的学习预算如下。")
        self.assertIn({"session_id": "old", "round": run.round}, updated.context_snapshot["excluded_history_rounds"])
        self.assertNotIn("南街", prompt)
        self.assertIn("北街", prompt)
        follow, same = await self.chat("old", "学习预算如何安排？")
        self.assertNotIn("南街", same)
        self.assertNotIn({"session_id": "new", "round": updated.round}, follow.context_snapshot["excluded_history_rounds"])
        self.assertIn("北街", same)

    async def test_forgetting_removes_indirect_references_without_mutating_prior_audits(self):
        item = await self.create_memory(scope_key="personal", topic="称呼", content="叫我小林")
        run, _ = await self.chat("old", "请概括学习预算。", "小林，学习预算如下。")
        self.assertIn("小林", context_prompt(run.context_snapshot))
        await self.client.delete(f"/api/memory/items/{item['id']}?expected_version=1")
        _, same = await self.chat("old", "请继续")
        _, other = await self.chat("new", "学习预算如何安排？")
        self.assertNotIn("小林", same)
        self.assertNotIn("小林", other)
        async with self.factory() as db:
            previous = await db.get(ResearchRun, run.id)
            self.assertEqual(previous.context_snapshot, run.context_snapshot)

    async def test_archive_reclaims_space_and_retains_versions_and_manual_priority(self):
        item = await self.create_memory()
        await self.add_message(content="学习预算现在改为 5100 元。")
        self.assertEqual(await self.extract(self.extraction_client(quote="学习预算现在改为 5100 元。")), [])
        endpoint = f"/api/memory/items/{item['id']}/archive"
        stale = await self.client.post(endpoint, json={"expected_version": 2})
        self.assertEqual(stale.status_code, 409)
        before = (await self.client.get(f"/api/memory/items?scope_key={self.a}")).json()
        self.assertEqual(before["core_char_used"], len(item["topic"] + item["content"]))
        response = await self.client.post(endpoint, json={"expected_version": 1})
        self.assertEqual(response.json()["status"], "archived")
        self.assertEqual((await self.snapshot())["core_memories"], [])
        after = (await self.client.get(f"/api/memory/items?scope_key={self.a}")).json()
        self.assertEqual(after["core_char_used"], 0)
        versions = (await self.client.get(f"/api/records/memory/{item['id']}/versions")).json()["items"]
        self.assertEqual([entry["version"] for entry in versions], [2, 1])
        self.assertEqual(versions[0]["snapshot"]["content"], item["content"])

    async def test_small_model_budget_preserves_constraints_and_exposes_omissions(self):
        await self.create_memory(kind="constraint")
        await self.create_memory(topic="无关背景", content="退休规划" * 250)
        await self.create_memory(topic="学习习惯", content="周六学习")
        snapshot = await self.snapshot(configuration={"models": [{"context_window": 4096}, {"context_window": 131072}]})
        self.assertEqual(snapshot["memory_selection"]["omitted"], 1)
        self.assertIn("7300", context_prompt(snapshot))
        self.assertIn("周六学习", context_prompt(snapshot))
        self.assertNotIn("退休规划", context_prompt(snapshot))

    async def test_core_memory_survives_restart_and_never_crosses_project(self):
        await self.create_memory()
        await self.create_memory(scope_key="personal", topic="偏好", content="偏好早上学习")
        await self.engine.dispose()
        restarted = create_async_engine(self.url, hide_parameters=True)
        async with async_sessionmaker(restarted, expire_on_commit=False)() as db:
            snapshot = await build_context_snapshot(db, "new", "安排学习", {"model_ids": ["model"]})
            self.assertIn("7300", context_prompt(snapshot))
            self.assertIn("早上", context_prompt(snapshot))
            other = await build_context_snapshot(db, "other", "预算", {"model_ids": ["model"]})
            self.assertNotIn("7300 元", context_prompt(other))
            self.assertIn("早上", context_prompt(other))
        await restarted.dispose()

    async def test_candidate_expired_and_rejected_are_not_core_facts(self):
        await self.create_memory(status="candidate", topic="想法", content="未确认的猜想")
        await self.create_memory(topic="旧预算", expires_at=(utcnow() - timedelta(days=1)).isoformat() + "Z")
        candidate = await self.create_memory(status="candidate", topic="驳回项", content="不能用于回答")
        response = await self.client.post(f"/api/memory/items/{candidate['id']}/reject", json={"expected_version": 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual((await self.snapshot())["core_memories"], [])

    async def test_expired_candidate_cannot_replace_an_active_constraint(self):
        original = await self.create_memory(kind="constraint")
        candidate = await self.create_memory(status="candidate", content="旧预算",
                                             expires_at=(utcnow() - timedelta(hours=1)).isoformat() + "Z")
        response = await self.client.post(f"/api/memory/items/{candidate['id']}/confirm", json={
            "expected_version": 1, "replace_id": original["id"], "replace_version": 1})
        self.assertEqual(response.status_code, 409)
        self.assertIn("7300", context_prompt(await self.snapshot()))

    async def test_conflict_needs_explicit_current_version_before_replacement(self):
        first = await self.create_memory()
        candidate = await self.create_memory(status="candidate", content="预算改为 5100 元")
        endpoint = f"/api/memory/items/{candidate['id']}/confirm"
        response = await self.client.post(endpoint, json={"expected_version": 1})
        self.assertEqual(response.status_code, 409)
        self.assertEqual((await self.snapshot())["core_memories"][0]["content"], first["content"])
        response = await self.client.post(endpoint, json={"expected_version": 1, "replace_id": first["id"], "replace_version": 1})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([item["content"] for item in (await self.snapshot())["core_memories"]], ["预算改为 5100 元"])
        self.assertEqual((await self.client.post(endpoint, json={"expected_version": 1})).status_code, 409)

    async def test_stale_edit_cannot_overwrite_and_restore_requires_confirmation(self):
        item = await self.create_memory()
        body = {"scope_key": self.a, "topic": "预算", "content": "预算 5000 元", "expected_version": 1}
        response = await self.client.put(f"/api/memory/items/{item['id']}", json=body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual((await self.client.put(f"/api/memory/items/{item['id']}", json=body)).status_code, 409)
        response = await self.client.post(f"/api/records/memory/{item['id']}/restore", json={"expected_version": 2, "restore_version": 1})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "candidate")
        self.assertEqual((await self.snapshot())["core_memories"], [])
        versions = (await self.client.get(f"/api/records/memory/{item['id']}/versions")).json()["items"]
        self.assertEqual([item["version"] for item in versions], [3, 2, 1])

    async def test_forgetting_removes_revision_content_and_suppresses_original_round(self):
        await self.add_message()
        await self.add_message("answer", content="推荐遵守预算 7300 元。", role="ai")
        item = await self.create_memory(source_message_ids=["source"])
        async with self.factory() as db:
            self.assertTrue(await recall_project_history(db, self.a, "预算"))
        response = await self.client.delete(f"/api/memory/items/{item['id']}?expected_version=1")
        self.assertEqual(response.status_code, 200)
        async with self.factory() as db:
            self.assertEqual(await recall_project_history(db, self.a, "预算"), [])
            versions = (await db.scalars(select(RecordVersion).where(RecordVersion.entity_id == item["id"]))).all()
            self.assertNotIn("7300 元", json.dumps([row.snapshot for row in versions], ensure_ascii=False))
            self.assertIsNotNone(await db.get(SessionMessage, "source"))
        snapshot = await self.snapshot()
        self.assertNotIn("7300 元", context_prompt(snapshot))
        self.assertEqual(snapshot["excluded_history_rounds"], [{"session_id": "old", "round": 1}])

    async def test_history_and_provenance_are_project_scoped(self):
        await self.add_message()
        await self.add_message("foreign", "other", "学习预算为 99999 元")
        response = await self.client.get(f"/api/projects/{self.a}/history", params={"query": "学习预算"})
        self.assertEqual([item["message_id"] for item in response.json()["items"]], ["source"])
        response = await self.client.post("/api/memory/items", json={"scope_key": self.a, "topic": "外部", "content": "不能串项目", "source_message_ids": ["foreign"]})
        self.assertEqual(response.status_code, 400)
        response = await self.client.put("/api/sessions/old/context", json={"project_id": self.b})
        self.assertEqual(response.status_code, 409)

    async def test_run_snapshot_freezes_constraints_and_next_run_records_changes(self):
        await self.create_memory()
        async with self.factory() as db:
            session, run = await claim_run(db, "new", "学习预算", "single", {"model_ids": ["model"]})
            run_id, snapshot = run.id, run.context_snapshot
            await db.commit()
        project = next(item for item in (await self.client.get("/api/projects")).json()["items"] if item["id"] == self.a)
        response = await self.client.put(f"/api/projects/{self.a}", json={"name": project["name"], "profile": {"goal": "完成课程", "constraints": "每周最多两小时"}, "expected_version": 1})
        self.assertEqual(response.status_code, 200)
        async with self.factory() as db:
            self.assertEqual((await db.get(ResearchRun, run_id)).context_snapshot, snapshot)
            self.assertIn("五小时", context_prompt(snapshot))
            await finish_run(db, run_id, "done")
            await db.commit()
        changed = await self.snapshot("old")
        self.assertIn("两小时", context_prompt(changed))
        self.assertEqual(changed["changes"][0]["before"], "每周最多五小时")

    async def test_decision_plan_versions_are_recalled_in_new_session(self):
        await self.add_message()
        body = {"title": "学习路径", "choice": "先完成基础课程", "rationale": "预算约束", "review_condition": "连续两周未推进时复盘",
                "milestones": [{"id": "first", "title": "完成第一章", "status": "todo"}], "source_message_ids": ["source"]}
        response = await self.client.post(f"/api/projects/{self.a}/decisions", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        decision_id = response.json()["id"]
        async with self.factory() as db:
            _, previous = await claim_run(db, "old", "保存课程计划", "single", {"model_ids": ["model"]})
            previous_id, previous_snapshot = previous.id, previous.context_snapshot
            await finish_run(db, previous.id, "done")
            await db.commit()
        body["expected_version"] = 1
        body["milestones"][0].update(status="done", progress="已完成练习")
        response = await self.client.put(f"/api/projects/{self.a}/decisions/{decision_id}", json=body)
        self.assertEqual(response.status_code, 200)
        snapshot = await self.snapshot()
        self.assertEqual(snapshot["decisions"][0]["milestones"][0]["status"], "done")
        self.assertTrue(any(change["type"] == "milestone" and change["id"] == decision_id
            and change["milestone_id"] == "first" and change["field"] == "status"
            and change["before"] == "todo" and change["after"] == "done" for change in snapshot["changes"]))
        async with self.factory() as db:
            self.assertEqual((await db.get(ResearchRun, previous_id)).context_snapshot, previous_snapshot)
        versions = (await self.client.get(f"/api/records/decision/{decision_id}/versions")).json()["items"]
        self.assertEqual(versions[-1]["snapshot"]["milestones"][0]["status"], "todo")

    async def test_same_second_changes_use_the_latest_snapshot_across_sessions(self):
        first = await self.snapshot("old")
        await self.create_memory()
        last = await self.snapshot("new")
        self.assertLess(first["captured_at"], last["captured_at"])
        same_second = utcnow().replace(microsecond=0)
        async with self.factory() as db:
            db.add_all([
                ResearchRun(id="a", session_id="old", round=9, question="之前的计划",
                            created_at=same_second, context_snapshot=first),
                ResearchRun(id="z", session_id="new", round=1, question="更新后的计划",
                            created_at=same_second, context_snapshot=last),
            ])
            await db.commit()
        self.assertEqual((await self.snapshot())["changes"], [])

    async def test_removed_decisions_and_milestones_do_not_restore_old_text_in_changes(self):
        async def checkpoint():
            async with self.factory() as db:
                _, run = await claim_run(db, "old", "检查学习计划", "single", {"model_ids": ["model"]})
                db.add(SessionMessage(session_id="old", type="user", content="检查学习计划", round=run.round))
                await finish_run(db, run.id, "done")
                await db.commit()

        await checkpoint()
        body = {"title": "ARCHIVED-DECISION-TITLE", "choice": "旧计划 A", "review_condition": "两周无进展时复盘",
                "milestones": [{"id": "removed", "title": "REMOVED-STEP-TEXT", "status": "todo"}]}
        created = await self.client.post(f"/api/projects/{self.a}/decisions", json=body)
        self.assertEqual(created.status_code, 201)
        decision_id = created.json()["id"]
        added = await self.snapshot()
        self.assertTrue(any(item["type"] == "decision" and item["id"] == decision_id and item["change"] == "added"
                            for item in added["changes"]))
        await checkpoint()
        body.update(choice="新计划 B", milestones=[], expected_version=1)
        updated = await self.client.put(f"/api/projects/{self.a}/decisions/{decision_id}", json=body)
        self.assertEqual(updated.status_code, 200)
        changed = await self.snapshot()
        self.assertTrue(any(item.get("field") == "choice" and item["before"] == "旧计划 A"
                            and item["after"] == "新计划 B" for item in changed["changes"]))
        removed = next(item for item in changed["changes"] if item["type"] == "milestone")
        self.assertEqual(removed, {"type": "milestone", "id": decision_id, "milestone_id": "removed", "change": "removed"})
        self.assertNotIn("REMOVED-STEP-TEXT", context_prompt(changed))
        self.assertEqual((await self.snapshot("other"))["decisions"], [])
        await checkpoint()
        body.update(status="archived", expected_version=2)
        archived = await self.client.put(f"/api/projects/{self.a}/decisions/{decision_id}", json=body)
        self.assertEqual(archived.status_code, 200)
        current = await self.snapshot()
        self.assertEqual(current["schema_version"], 2)
        self.assertEqual(current["decisions"], [])
        self.assertEqual(current["changes"], [{"type": "decision", "id": decision_id, "change": "removed"}])
        self.assertNotIn("ARCHIVED-DECISION-TITLE", context_prompt(current))
        self.assertNotIn("新计划 B", context_prompt(current))

    async def test_project_permissions_are_enforced_before_paid_calls(self):
        response = await self.client.put(f"/api/projects/{self.a}", json={"name": "Restricted", "allow_web_search": False, "allowed_model_ids": ["model"], "expected_version": 1})
        self.assertEqual(response.status_code, 200)
        from fastapi import HTTPException
        with self.assertRaises(HTTPException):
            await self.snapshot(web_search=True)
        with self.assertRaises(HTTPException):
            await self.snapshot(model_ids=["foreign-model"])

    async def test_actual_single_model_input_contains_confirmed_memory_and_history_only(self):
        await self.create_memory()
        await self.create_memory(status="candidate", topic="未确认", content="绝不可带入的猜测 18291")
        await self.add_message()
        captured = []

        class CaptureClient(ReplayChatCompletionClient):
            async def create_stream(self, messages, **kwargs):
                captured.append(str(messages))
                async for item in super().create_stream(messages, **kwargs):
                    yield item

        client = CaptureClient(["结合当前预算，建议先选基础课程。"])
        with patch("app.routers.single_chat.create_model_client", return_value=client):
            response = await self.client.post("/api/chat/send", json={"session_id": "new", "model_id": "model", "message": "按学习预算给我建议"})
        self.assertEqual(response.status_code, 202, response.text)
        self.assertTrue(captured)
        self.assertIn("7300", captured[0])
        self.assertIn("每周最多五小时", captured[0])
        self.assertNotIn("猜测 18291", captured[0])
        async with self.factory() as db:
            run = await db.get(ResearchRun, response.json()["run_id"])
            self.assertEqual(run.status, "done")
            sources = (await db.scalars(select(EvidenceItem).where(EvidenceItem.run_id == run.id))).all()
            self.assertIn("memory", {item.kind for item in sources})
            self.assertIn("history", {item.kind for item in sources})

    async def test_extraction_records_immediately_and_rejects_fabricated_provenance(self):
        await self.add_message()
        result = {"memories": [
            {"topic": "学习预算", "kind": "constraint", "content": "预算 7300 元", "source_message_id": "source", "quote": "预算固定为 7300 元"},
            {"topic": "臆造", "content": "不应保存", "source_message_id": "source", "quote": "原文里没有的句子"},
        ]}
        client = SimpleNamespace(create=AsyncMock(return_value=SimpleNamespace(content=json.dumps(result))), close=AsyncMock())
        with patch("app.services.projects.memory_candidates.create_model_client", return_value=client):
            response = await self.client.post("/api/memory/extract", json={"session_id": "old", "model_id": "model"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["items"]), 1)
        self.assertEqual(response.json()["items"][0]["status"], "confirmed")
        self.assertEqual(response.json()["items"][0]["origin"], "automatic")
        self.assertEqual((await self.snapshot())["core_memories"][0]["content"], "预算固定为 7300 元")

    def extraction_client(self, message_id="source", quote="学习预算固定为 7300 元，不可提高。", topic="预算"):
        result = {"memories": [{"topic": topic, "kind": "constraint", "content": "模型改写不作为事实保存",
                                "source_message_id": message_id, "quote": quote}]}
        return SimpleNamespace(create=AsyncMock(return_value=SimpleNamespace(
            content=json.dumps(result), finish_reason="stop")), close=AsyncMock())

    async def extract(self, client):
        with patch("app.services.projects.memory_candidates.create_model_client", return_value=client):
            response = await self.client.post("/api/memory/extract", json={"session_id": "old", "model_id": "model"})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["items"]

    async def test_defaults_automatically_save_after_answer_without_confirmation(self):
        settings = (await self.client.get("/api/memory/settings")).json()
        self.assertTrue(settings["enabled"])
        self.assertTrue(settings["suggest_after_run"])
        async def reply(messages, **kwargs):
            message = json.loads(messages[-1].content)["user_messages"][-1]
            return SimpleNamespace(content=json.dumps({"memories": [{"topic": "学习偏好", "kind": "preference",
                "quote": message["content"], "source_message_id": message["id"]}]}), finish_reason="stop")
        client = SimpleNamespace(create=AsyncMock(side_effect=reply), close=AsyncMock())
        with patch("app.services.projects.memory_candidates.create_model_client", return_value=client), \
             patch("app.routers.single_chat.create_model_client", return_value=ReplayChatCompletionClient(["好的"])):
            response = await self.client.post("/api/chat/send", json={"session_id": "old", "model_id": "model",
                "message": "我习惯每周六上午学习两小时。"})
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(client.create.await_count, 1)
        async with self.factory() as db:
            run = await db.get(ResearchRun, response.json()["run_id"])
            self.assertEqual(run.stats["memory_saved"], 1)
            self.assertEqual(run.status, "done")
        snapshot = await self.snapshot()
        self.assertEqual(snapshot["core_memories"][0]["content"], "我习惯每周六上午学习两小时。")
        self.assertEqual((await self.snapshot("other"))["core_memories"], [])

    async def test_automatic_update_is_versioned_and_duplicate_is_skipped(self):
        await self.add_message()
        first = (await self.extract(self.extraction_client()))[0]
        self.assertEqual(await self.extract(self.extraction_client()), [])
        self.assertEqual(await self.extract(self.extraction_client(topic="预算重复主题")), [])
        await self.add_message("new-source", content="学习预算现在改为 5100 元。", round_no=2)
        # MySQL DATETIME can store both messages with the same second.
        async with self.factory() as db:
            source = await db.get(SessionMessage, "source")
            (await db.get(SessionMessage, "new-source")).created_at = source.created_at
            await db.commit()
        changed = (await self.extract(self.extraction_client("new-source", "学习预算现在改为 5100 元。")))[0]
        self.assertEqual(changed["id"], first["id"])
        self.assertEqual(changed["version"], 2)
        revisions = (await self.client.get(f"/api/records/memory/{first['id']}/versions")).json()["items"]
        self.assertEqual([item["reason"] for item in revisions], ["自动提取并记录"] * 2)
        self.assertEqual((await self.snapshot())["core_memories"][0]["content"], changed["content"])

    async def test_forgetting_and_concurrent_manual_edit_block_late_extraction(self):
        await self.add_message()
        first = (await self.extract(self.extraction_client()))[0]
        await self.add_message("new-source", content="学习预算现在改为 5100 元。", round_no=2)
        client = self.extraction_client("new-source", "学习预算现在改为 5100 元。")
        original = client.create.return_value
        async def edit_during_call(*args, **kwargs):
            response = await self.client.put(f"/api/memory/items/{first['id']}", json={
                "scope_key": self.a, "topic": "预算", "content": "用户手动修正为 4200 元", "expected_version": 1})
            self.assertEqual(response.status_code, 200, response.text)
            return original
        client.create.side_effect = edit_during_call
        self.assertEqual(await self.extract(client), [])
        self.assertIn("4200", (await self.snapshot())["core_memories"][0]["content"])
        # Forget a separate source-backed item while its extraction is in flight.
        second = await self.create_memory(topic="旧条目", source_message_ids=["new-source"])
        client = self.extraction_client("new-source", "学习预算现在改为 5100 元。", "新主题")
        original = client.create.return_value
        async def forget_during_call(*args, **kwargs):
            response = await self.client.delete(f"/api/memory/items/{second['id']}?expected_version=1")
            self.assertEqual(response.status_code, 200)
            return original
        client.create.side_effect = forget_during_call
        self.assertEqual(await self.extract(client), [])
        self.assertEqual(await self.extract(self.extraction_client()), [])

    async def test_disabled_switch_is_rechecked_after_provider_returns(self):
        from app.services.projects.memory_candidates import extract_candidates
        await self.add_message()
        client = self.extraction_client()
        original = client.create.return_value
        async def disable(*args, **kwargs):
            await self.client.put("/api/memory/settings", json={"enabled": True, "suggest_after_run": False})
            return original
        client.create.side_effect = disable
        with patch("app.services.projects.memory_candidates.create_model_client", return_value=client):
            async with self.factory() as db:
                self.assertEqual(await extract_candidates(db, "old", "model", automatic=True), [])
                await db.commit()
        self.assertEqual((await self.snapshot())["core_memories"], [])
        # A manual retry is still available when only automatic extraction is off.
        self.assertEqual(len(await self.extract(self.extraction_client())), 1)
        await self.client.put("/api/memory/settings", json={"enabled": False})
        self.assertEqual((await self.snapshot())["core_memories"], [])

    async def test_credentials_and_truncated_responses_never_become_memory(self):
        await self.add_message(content="我的密码是 fixture-only-placeholder")
        private = self.extraction_client(quote="我的密码是 fixture-only-placeholder")
        self.assertEqual(await self.extract(private), [])
        private.create.assert_not_awaited()
        await self.add_message("public", content="学习预算固定为 7300 元，不可提高。", round_no=2)
        client = self.extraction_client("public")
        client.create.return_value.finish_reason = "length"
        with patch("app.services.projects.memory_candidates.create_model_client", return_value=client):
            response = await self.client.post("/api/memory/extract", json={"session_id": "old", "model_id": "model"})
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("fixture-only-placeholder", client.create.await_args.args[0][-1].content)
        self.assertEqual((await self.snapshot())["core_memories"], [])

    async def test_versioned_ten_round_plan_keeps_corrected_constraints_in_actual_inputs(self):
        scenario = json.loads((Path(__file__).parent / "fixtures/planning_timeline_v1.json").read_text(encoding="utf-8"))
        memory = await self.create_memory()
        await self.create_memory(topic="未确认预算", content="候选预算为 18291 元", status="candidate")
        await self.create_memory(scope_key=self.b, topic="外部预算", content="另一个项目预算为 99999 元")
        decision = await self.client.post(f"/api/projects/{self.a}/decisions", json={
            "title": "基础课程优先", "choice": "先完成基础课程", "rationale": "控制预算和投入时间",
            "review_condition": "连续两周未推进时复盘",
            "milestones": [{"id": "first", "title": "完成第一章", "status": "todo"}],
        })
        self.assertEqual(decision.status_code, 201, decision.text)
        captured = []

        class CaptureClient(ReplayChatCompletionClient):
            async def create_stream(self, messages, **kwargs):
                captured.append("\n".join(item.content for item in messages if isinstance(item.content, str)))
                async for item in super().create_stream(messages, **kwargs):
                    yield item

        versions, first_snapshot = [], None
        for index, step in enumerate(scenario["rounds"]):
            with self.subTest(turn=index + 1):
                if step.get("update_budget"):
                    changed = await self.client.put(f"/api/memory/items/{memory['id']}", json={
                        "scope_key": self.a, "topic": "预算", "content": "预算改为 5100 元",
                        "expected_version": 1,
                    })
                    self.assertEqual(changed.status_code, 200, changed.text)
                if step.get("reopen_database"):
                    await SessionTitleTasks.shutdown()
                    self.patch.stop()
                    await self.engine.dispose()
                    self.engine = create_async_engine(self.url, hide_parameters=True)
                    self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
                    self.patch = patch("app.core.database.AsyncSessionLocal", self.factory)
                    self.patch.start()
                client = CaptureClient([f"承诺-沿用基础课程，依据 {step['budget']} 元预算决定付费。"])
                with patch("app.routers.single_chat.create_model_client", return_value=client):
                    response = await self.client.post("/api/chat/send", json={
                        "session_id": step["session"], "model_id": "model", "message": step["question"],
                    })
                self.assertEqual(response.status_code, 202, response.text)
                prompt = captured[-1]
                payload = json.loads(re.findall(r"<project_context>\n(.*?)\n</project_context>", prompt, re.S)[-1])
                self.assertEqual(len(payload["core_memories"]), 1)
                current = payload["core_memories"][0]
                self.assertIn(step["budget"], current["content"])
                self.assertEqual(current["version"], step["version"])
                self.assertIn("每周最多五小时", prompt)
                self.assertIn("连续两周未推进时复盘", prompt)
                self.assertIn("完成第一章", prompt)
                self.assertNotIn("18291 元", prompt)
                self.assertNotIn("99999 元", prompt)
                if step.get("update_budget"):
                    self.assertTrue(any(item.get("id") == memory["id"] and item["change"] == "updated" for item in payload["changes"]))
                    self.assertIn("说明约束变化对旧方案的影响", prompt)
                    # Keep the user's recorded choice, but not the assistant's
                    # answer tied to the superseded budget.
                    self.assertIn("先完成基础课程", prompt)
                    self.assertNotIn("承诺-沿用基础课程", prompt)
                elif index and step["session"] == scenario["rounds"][index - 1]["session"]:
                    self.assertIn("承诺-沿用基础课程", prompt)
                if step["version"] == 2:
                    self.assertNotIn("7300 元", prompt)
                async with self.factory() as db:
                    run = await db.get(ResearchRun, response.json()["run_id"])
                    self.assertEqual(run.status, "done")
                    versions.append(run.context_snapshot["core_memories"][0]["version"])
                    if first_snapshot is None:
                        first_snapshot = (run.id, run.context_snapshot)
        self.assertEqual(len(captured), 10)
        self.assertEqual(versions, [1] * 5 + [2] * 5)
        async with self.factory() as db:
            self.assertEqual((await db.get(ResearchRun, first_snapshot[0])).context_snapshot, first_snapshot[1])


@unittest.skipUnless(os.environ.get("RUN_MYSQL_CONCURRENCY") == "1", "Opt in to isolated MySQL schema tests")
class MySQLMemoryTests(MemoryIntegrationTests):
    mysql = True


class InputBudgetTests(unittest.TestCase):
    def test_short_confirmed_facts_remain_citable(self):
        source = {"id": "M0123456789ab", "title": "时间约束", "kind": "memory", "excerpt": "每周最多五小时"}
        question, _, actual, stats = fit_input(context_window=8192, system_prompt="遵守约束",
            question="安排学习计划", history=[], sources=[source])
        self.assertEqual(actual, [source])
        self.assertIn(source["id"], question)
        self.assertEqual(stats["omitted_source_ids"], [])

    def test_combined_budget_preserves_question_and_never_claims_omitted_sources(self):
        sources = [{"id": f"W{index:012x}", "title": "Source", "url": "https://example.com", "excerpt": "evidence " * 2000} for index in range(30)]
        question, history, actual, stats = fit_input(context_window=8192, system_prompt="Follow constraints",
            question="决定性约束：最多五小时。", history=[{"content": "old " * 3000}] * 10, sources=sources)
        self.assertIn("最多五小时", question)
        self.assertLess(stats["estimated_input_tokens"] + stats["reserved_output_tokens"], 8192)
        for item in actual:
            self.assertIn(item["id"], question)
        for item_id in stats["omitted_source_ids"]:
            self.assertNotIn(item_id, question)
        with self.assertRaises(ContextLimitError):
            fit_input(context_window=4096, system_prompt="", question="重要约束" * 10000, history=[], sources=[])


if __name__ == "__main__":
    unittest.main()
