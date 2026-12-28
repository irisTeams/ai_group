"""Exercise real input preparation and AutoGen dispatch, with no network or paid model."""
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from autogen_core import Image
from autogen_core.models import AssistantMessage, CreateResult, RequestUsage, UserMessage
from autogen_ext.models.replay import ReplayChatCompletionClient
from fastapi import HTTPException
from PIL import Image as PILImage

from app.models.attachments import ChatAttachment
from app.models.orm import ModelConfig, SessionMessage
from app.models.research import ResearchRun
from app.repositories.memory_history import expand_history_exclusions
from app.repositories.sessions import context_message_text
from app.services.attachments.parser import model_message
from app.services.discussion import context
from app.services.discussion.context import count_tokens
from app.services.discussion.history import MAX_BODIES, load_history, model_history_context, select_history
from app.services.discussion.history_compaction import MAX_HISTORY_INPUT, message_cost
from app.services.discussion.input_context import fit_input
from tests import test_decision_flow as fixtures


def capture(calls):
    class Client(ReplayChatCompletionClient):
        def __init__(self, model):
            super().__init__(["unused"], model_info={
                "vision": model.accepts_image, "function_calling": False, "json_output": False,
                "family": "unknown", "structured_output": False,
            })
            self.mid = model.id

        async def create_stream(self, messages, **kwargs):
            calls.append((self.mid, list(messages), kwargs["extra_create_args"]["max_tokens"]))
            text = "建议先试用，尚未确认维护费用。"
            yield text
            yield CreateResult(content=text, finish_reason="stop", cached=False,
                               usage=RequestUsage(prompt_tokens=1000, completion_tokens=25))

    return Client


def user(round_no, content, **metadata):
    return SessionMessage(id=f"u{round_no}", session_id="session", round=round_no, type="user",
                          phase="chat", content=content, metadata_=metadata)


def answer(round_no, content, **metadata):
    return SessionMessage(id=f"a{round_no}", session_id="session", round=round_no, type="ai",
                          model_id="one", phase="aggregation", content=content, metadata_=metadata)


def jpeg():
    data = io.BytesIO()
    PILImage.new("RGB", (16, 8), "white").save(data, "JPEG")
    return data.getvalue()


class CompactionFlowTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.DecisionFlowTests.asyncSetUp
    asyncTearDown = fixtures.DecisionFlowTests.asyncTearDown
    start = fixtures.DecisionFlowTests.start
    saved = fixtures.DecisionFlowTests.saved

    async def seed(self):
        padding = "核对会议资料。" * 20
        questions = {
            1: padding + "总预算上限 7250 元。必须在 2027-04-17 前验收。" + padding,
            7: padding + "更正，截止日改为 2027-04-13，以这次为准。" + padding,
            12: padding + "我们已决定只做离线试点。" + padding,
            26: padding + "墨鸦工厂由顾彤对接。" + padding,
            92: "这周的核对表还沿用吗？",
        }
        answers = {
            5: padding + "未解决的分歧是夜间维护责任。" + padding,
            92: "上次建议先试用，尚未签约。",
        }
        async with self.factory() as db:
            (await db.get(ModelConfig, "one")).context_window = 4096
            (await db.get(ModelConfig, "two")).context_window = 65536
            for number in range(1, 93):
                db.add(user(number, questions.get(number, f"现场记录{number}。" + "例会纪要已收。" * 5)))
                db.add(answer(number, answers.get(number, f"提议编号{number}。" + "记录后续讨论。" * 3)))
            await db.commit()
        return questions[1]

    def assert_history(self, messages, *, compressed):
        self.assertIsInstance(messages[-1], UserMessage)
        users = "\n".join(item.content for item in messages[1:-1] if isinstance(item, UserMessage))
        assistants = "\n".join(item.content for item in messages[1:-1] if isinstance(item, AssistantMessage))
        for text in ("总预算上限 7250 元", "必须在 2027-04-17 前验收", "截止日改为 2027-04-13",
                     "已决定只做离线试点", "墨鸦工厂由顾彤对接", "这周的核对表还沿用吗"):
            self.assertIn(text, users)
            self.assertNotIn(text, assistants)
        for text in ("未解决的分歧是夜间维护责任", "上次建议先试用，尚未签约"):
            self.assertIn(text, assistants)
            self.assertNotIn(text, users)
        if compressed:
            self.assertIn("[1轮 用户摘录]", users)
            self.assertIn("[5轮 AI摘录]", assistants)
        else:
            self.assertNotIn("摘录]", users + assistants)

    def assert_stats(self, stats, window, *, compressed):
        self.assertEqual(stats["context_window"], window)
        self.assertLessEqual(stats["estimated_input_tokens"] + stats["reserved_output_tokens"], int(window * .85))
        self.assertLessEqual(stats["history_input_tokens"], MAX_HISTORY_INPUT)
        self.assertNotIn("7250", json.dumps(stats, ensure_ascii=False))
        self.assertTrue(set(stats["summarized_history_rounds"]) <= set(stats["included_history_rounds"]))
        if compressed:
            self.assertGreater(stats["compressed_history_messages"], 0)
            self.assertGreater(stats["omitted_history_messages"], 0)
            self.assertTrue({1, 5, 7, 12, 26} <= set(stats["summarized_history_rounds"]))
        else:
            self.assertGreater(stats["history_input_tokens"], 8000)
            self.assertEqual(stats["omitted_history_messages"], 0)
            self.assertEqual(stats["compressed_history_messages"], 0)
            self.assertEqual(stats["summarized_history_rounds"], [])

    async def test_multi_turn_single_chat_tracks_actual_summary_dependencies_without_mutating_history(self):
        original, calls = await self.seed(), []
        with patch("app.routers.single_chat.create_model_client", side_effect=capture(calls)):
            for question in ("墨鸦工厂的维护联系人怎么安排？", "墨鸦工厂的计划如何调整？"):
                receipt, tasks = await self.start(question=question)
                await tasks()
                run, messages, events, ledger = await self.saved(receipt)
                self.assertEqual(run.status, "done")
                self.assertEqual([row.phase for row in ledger if row.phase != "session_title"], ["chat"])
                stats = messages[0].metadata_["context"]
                self.assert_stats(stats, 4096, compressed=True)
                for item in events:
                    if item["type"] in ("start", "complete"):
                        self.assertEqual(item["metadata"]["context"], stats)
        self.assertEqual(len(calls), 2)
        self.assert_history(calls[0][1], compressed=True)
        self.assertIn("墨鸦工厂的维护联系人怎么安排", str(calls[1][1][1:-1]))
        async with self.factory() as db:
            self.assertEqual((await db.get(SessionMessage, "u1")).content, original)
            blocked = await expand_history_exclusions(db, None, {("session", 1)}, session_id="session")
            self.assertTrue({("session", n) for n in (1, 93, 94)} <= blocked)
            filtered = await load_history(db, "session", 95, {"excluded_history_rounds": [
                {"session_id": sid, "round": number} for sid, number in blocked]})
        self.assertFalse({1, 93, 94} & {item["round"] for item in filtered.messages})
        self.assertNotIn("7250", str(filtered))

    async def test_different_windows_across_real_proposal_review_and_aggregation_calls(self):
        await self._assert_mixed_windows()

    async def test_byte_fallback_keeps_peer_material_and_early_facts_in_a_4096_window(self):
        # No cached count from another test may bypass the conservative path.
        context._count_tokens_piece.cache_clear()
        self.addCleanup(context._count_tokens_piece.cache_clear)
        with patch.object(context, "_local_encoder", return_value=None):
            await self._assert_mixed_windows()

    async def _assert_mixed_windows(self):
        await self.seed()
        calls = []
        receipt, tasks = await self.start(mode="discussion", question="墨鸦工厂的维护联系人怎么安排？",
                                          model_ids=["one", "two"], max_response_models=0)
        with patch("app.services.discussion.debate_service.create_model_client", side_effect=capture(calls)), \
             patch("app.services.discussion.history.context_message_text", wraps=context_message_text) as fetch:
            await tasks()
        run, messages, _, ledger = await self.saved(receipt)
        self.assertEqual(run.status, "done")
        self.assertEqual(len(calls), 5)
        self.assertEqual(len([row for row in ledger if row.phase != "session_title"]), 5)
        self.assertEqual(fetch.await_count, 8)  # 184 messages, once for all participants
        for mid, payload, output in calls:
            self.assert_history(payload, compressed=mid == "one")
            self.assertLess(sum(count_tokens(item.content) for item in payload) + output,
                            4096 if mid == "one" else 65536)
        for item in messages:
            self.assert_stats(item.metadata_["context"], 4096 if item.model_id == "one" else 65536,
                              compressed=item.model_id == "one")

    async def test_whole_cancelled_turns_unusable_messages_and_excluded_attachments_stay_private(self):
        async with self.factory() as db:
            for number, status in enumerate(("cancelled", "interrupted", "failed", "running", "done"), 1):
                db.add(ResearchRun(session_id="session", round=number, question="旧问题", status=status,
                                   options={"superseded": number == 5}))
                db.add(user(number, f"必须保密{number}"))
                db.add(answer(number, "这是一条完整的提案。", status="complete"))
            db.add(user(6, "隐藏附件", attachments=[{"id": "hidden"}]))
            db.add(answer(7, "遗留失败文本", status="failed"))
            db.add(user(8, "仅这条可见。"))
            await db.flush()
            db.add(ChatAttachment(id="hidden", message_id="u6", filename="hidden.txt",
                                  mime_type="text/plain", kind="document", data=b"leak", text="LEAK", size=4))
            await db.commit()
            history = await load_history(db, "session", 9, {
                "excluded_history_rounds": [{"session_id": "session", "round": 6}]}, question="保密")
        self.assertEqual([item["round"] for item in history.messages], [8])
        self.assertEqual(history.total, 1)
        self.assertFalse(history.documents)
        self.assertFalse(history.file_rounds)

    async def test_oversized_archive_prefilters_middle_constraint_before_bounded_body_fetch(self):
        async with self.factory() as db:
            for number in range(1, MAX_BODIES + 200):
                db.add(user(number, "这条记录中有硬要求，必须使用离线版本。" if number == 43 else "简单跟进。"))
            await db.commit()
            with patch("app.services.discussion.history.context_message_text", wraps=context_message_text) as fetch:
                history = await load_history(db, "session", MAX_BODIES + 200, {}, question="离线版本能运行吗？")
        received = [key for call in fetch.await_args_list for key in call.args[2]]
        self.assertEqual(len(received), MAX_BODIES)
        self.assertIn("u43", received)
        self.assertTrue(all(len(call.args[2]) <= 24 for call in fetch.await_args_list))
        _, fitted, _, stats = fit_input(context_window=4096, system_prompt="助手", question="离线版本能运行吗？",
                                        history=select_history(history.messages, "one", 4096), sources=[])
        self.assertIn(43, stats["included_history_rounds"])
        self.assertTrue(any("必须使用离线版本" in row["content"] for row in fitted))

    async def test_text_participant_never_fetches_unreadable_historical_image(self):
        calls = []
        async with self.factory() as db:
            (await db.get(ModelConfig, "one")).accepts_image = False
            db.add(user(1, "图中事项尚需确认。", attachments=[{"id": "image"}]))
            await db.flush()
            db.add(ChatAttachment(id="image", message_id="u1", filename="private.jpg",
                                  mime_type="image/jpeg", kind="image", data=b"invalid", size=7))
            await db.commit()
        receipt, tasks = await self.start(question="继续")
        with patch("app.routers.single_chat.create_model_client", side_effect=capture(calls)), \
             patch("app.services.discussion.history.history_payloads", side_effect=AssertionError("unselected file")):
            await tasks()
        run, messages, _, _ = await self.saved(receipt)
        self.assertEqual(run.status, "done")
        self.assertIn("历史图片本轮未重读", str(calls))
        self.assertNotIn("private.jpg", str(calls))
        self.assertEqual(messages[0].metadata_["context"]["omitted_history_images"], 1)

    async def test_unread_document_names_and_bodies_do_not_reach_the_model(self):
        calls = []
        ids = [f"note-{number:02}" for number in range(12)]
        async with self.factory() as db:
            (await db.get(ModelConfig, "one")).context_window = 4096
            for number, key in enumerate(ids, 1):
                db.add(user(number, "这份材料留作参考。", attachments=[{"id": key}]))
            await db.flush()
            for number, key in enumerate(ids, 1):
                db.add(ChatAttachment(id=key, message_id=f"u{number}", filename=key + ".txt",
                                      mime_type="text/plain", kind="document", data=b"text",
                                      text=f"DOCUMENT-{key}", size=4))
            await db.commit()
        receipt, tasks = await self.start(question="仅核对 note-00.txt 的内容。")
        with patch("app.routers.single_chat.create_model_client", side_effect=capture(calls)):
            await tasks()
        run, messages, _, _ = await self.saved(receipt)
        self.assertEqual(run.status, "done")
        stats = messages[0].metadata_["context"]
        read = {item["id"] for item in stats["attachments"]}
        self.assertEqual(read, {ids[0]})
        self.assertGreater(stats["omitted_history_documents"], 0)
        self.assertEqual(stats["omitted_history_documents"], len(ids) - len(read))
        prompt = str(calls)
        for key in ids:
            self.assertEqual(key in prompt, key in read)
            self.assertEqual(f"DOCUMENT-{key}" in prompt, key in read)

        async with self.factory() as db:
            db.add(ChatAttachment(id="today", filename="today.txt", mime_type="text/plain", kind="document",
                                  data=b"text", text="THIS-CURRENT-FILE", size=4))
            await db.commit()
        receipt, tasks = await self.start(question="仅核对 today.txt 的内容。", attachment_ids=["today"])
        with patch("app.routers.single_chat.create_model_client", side_effect=capture(calls)), \
             patch("app.services.discussion.history.history_payloads", side_effect=AssertionError("unselected file")):
            await tasks()
        run, messages, _, _ = await self.saved(receipt)
        self.assertEqual(run.status, "done")
        self.assertEqual(messages[0].metadata_["context"]["omitted_history_documents"], len(ids))
        self.assertIn("THIS-CURRENT-FILE", str(calls[-1]))
        self.assertNotIn("DOCUMENT-note", str(calls[-1]))

    async def test_large_old_image_can_be_removed_without_silencing_a_valid_new_attachment(self):
        calls, data = [], jpeg()
        async with self.factory() as db:
            model = await db.get(ModelConfig, "one")
            model.accepts_image = True
            model.context_window = 65536
            db.add(user(1, "上次现场记录。", attachments=[{"id": "old"}]))
            await db.flush()
            for key in ("old", "current"):
                db.add(ChatAttachment(id=key, message_id="u1" if key == "old" else None, filename=key + ".jpg",
                                      mime_type="image/jpeg", kind="image", data=data, size=len(data)))
            await db.commit()
        receipt, tasks = await self.start(question="结合上轮图片分析本次附件", attachment_ids=["current"])
        from app.services.models.input_policy import validate_model_messages

        def small_gateway(model, messages, system):
            validate_model_messages(model, messages, system)
            if sum(isinstance(part, Image) for item in messages if isinstance(item.content, list)
                   for part in item.content) > 1:
                raise HTTPException(413, "两张图的编码体积超过请求上限")

        with patch("app.routers.single_chat.create_model_client", side_effect=capture(calls)), \
             patch("app.services.discussion.history.validate_model_messages", side_effect=small_gateway) as guard:
            await tasks()
        run, messages, _, _ = await self.saved(receipt)
        self.assertEqual(run.status, "done")
        self.assertEqual(guard.call_count, 2)
        self.assertEqual(len(calls), 1)
        self.assertIn("历史图片本轮未重读", calls[0][1][1].content)
        self.assertIsInstance(calls[0][1][-1].content[1], Image)
        stats = messages[0].metadata_["context"]
        self.assertEqual(stats["omitted_history_images"], 1)
        self.assertEqual(stats["history_input_tokens"], count_tokens(calls[0][1][1].content) + 16)


class CompactionBudgetTests(unittest.TestCase):
    def test_specific_old_limits_and_recent_corrections_outrank_repeated_budget_chatter(self):
        background = "x" * 1800
        history = [
            {"role": "user", "round": 1, "phase": "chat",
             "content": background + "总预算上限预留 8150 元，必须支持无网运行" + background},
            {"role": "assistant", "round": 1, "phase": "debate",
             "content": "补充说明。" * 80 + "未解决的分歧是数据留存周期。" + "补充说明。" * 80},
            {"role": "user", "round": 2, "phase": "chat",
             "content": "补充说明。" * 80 + "更正，金额改成 7420 元。" + "补充说明。" * 80},
        ]
        history.extend({"role": "user", "phase": "chat", "round": i, "content": f"讨论预算的第 {i} 个备选方案。"}
                       for i in range(3, 104))
        history.append({"role": "assistant", "round": 103, "phase": "chat", "content": "今天的备选是本地安装。"})
        _, selected, _, stats = fit_input(context_window=4096, system_prompt="核对", question="预算如何？",
                                         history=select_history(history, "one", 4096), max_input_tokens=970, sources=[])
        text = "\n".join(item["content"] for item in selected)
        for fact in ("8150 元", "必须支持无网运行", "数据留存周期", "金额改成 7420 元", "今天的备选是本地安装"):
            self.assertIn(fact, text)
        self.assertLess(text.index("8150 元"), text.index("7420 元"))
        self.assertEqual(stats["summarized_history_rounds"], [1, 2])
        self.assertLessEqual(stats["estimated_input_tokens"], 970)

    def test_explicit_turn_reference_beats_generic_recency_without_a_shared_keyword(self):
        history = [{"role": "user", "round": i, "phase": "chat", "content": "讨论中。" * 50,
                    "_requested": i == 3} for i in range(1, 52)]
        history[2]["content"] = "北门接驳。" + "讨论中。" * 200 + "最后到西湖校区。"
        _, selected, _, stats = fit_input(context_window=4096, system_prompt="", question="请回看第3轮。",
                                         history=select_history(history, "one", 4096), max_input_tokens=640, sources=[])
        self.assertIn(3, stats["summarized_history_rounds"])
        self.assertIn("北门接驳", selected[0]["content"])
        self.assertIn("最后到西湖校区", selected[0]["content"])

    def test_model_and_current_media_limit_only_historical_slots(self):
        image = SimpleNamespace(kind="image", data=jpeg(), filename="photo.jpg")
        model = SimpleNamespace(accepts_image=True, api_base="https://example.invalid/v1", name="model")
        history = [{"round": n, "role": "user", "phase": "chat", "content": f"拍摄记录 {n}",
                    "attachments": [image]} for n in range(1, 5)]
        # Generic gateways allow 6 images. Five new photos leave one old slot.
        ranked = select_history(history, "one", 131072, model=model, current=[image] * 5)
        self.assertEqual([len(item["attachments"]) for item in ranked], [0, 0, 0, 1])
        self.assertTrue(all("历史图片本轮未重读" in item["content"] for item in ranked[:3]))
        self.assertTrue(all(item["attachments"] == [image] for item in history))
        _, fitted, _, stats = fit_input(context_window=4096, system_prompt="", question="继续", history=ranked,
                                        sources=[], image_token_cost=8192)
        self.assertFalse(any(item["attachments"] for item in fitted))
        self.assertIn("历史图片本轮未重读", fitted[-1]["content"])
        # The historic fallback cannot bypass validation of invalid current media.
        current = [model_message("分析", [image] * 7)]
        with self.assertRaises(HTTPException) as caught:
            model_history_context(fitted, model, current, "", stats)
        self.assertEqual(caught.exception.status_code, 413)

    def test_compaction_accounts_for_current_question_media_evidence_peers_and_spending_limit(self):
        pad = "整理材料。" * 200
        history = [
            {"role": "user", "round": 1, "phase": "chat", "content": pad + "预算上限 640 元。" + pad},
            {"role": "user", "round": 2, "phase": "chat", "content": "最近一轮提问。"},
            {"role": "assistant", "round": 2, "phase": "chat", "content": "最近一轮答复。"},
        ]
        sources = [{"id": "W0123456789ab", "kind": "web", "title": "条件", "excerpt": pad * 6}]
        for allowance, media in ((2500, 0), (3600, 900), (5200, 1024)):
            with self.subTest(allowance=allowance, media=media):
                current, selected, visible, stats = fit_input(
                    context_window=16384, max_input_tokens=allowance, reserved_output_tokens=3000,
                    system_prompt="必须遵守用户约束", question="当前不可省略的问题", image_tokens=media,
                    history=select_history(history, "one", 16384), sources=sources,
                    discussion_sections=["待审核的提案。" + pad * 4, "反例。" + pad * 5])
                self.assertLessEqual(stats["estimated_input_tokens"], allowance)
                self.assertEqual(stats["history_input_tokens"], sum(message_cost(item, 4096) for item in selected))
                self.assertEqual(stats["estimated_input_tokens"], stats["history_input_tokens"] + media +
                                 count_tokens("必须遵守用户约束") + count_tokens(current) + 128)
                self.assertIn("当前不可省略的问题", current)
                self.assertIn("待审核的提案", current)
                self.assertIn("反例", current)
                self.assertTrue(visible)
                self.assertIn("预算上限 640 元", selected[0]["content"])
                self.assertEqual([item["content"] for item in selected[-2:]], ["最近一轮提问。", "最近一轮答复。"])
                self.assertEqual(stats["summarized_history_rounds"], [1])
