"""Current and historical files sharing names never silently change the requested evidence."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from autogen_core import Image

from app.models.attachments import ChatAttachment
from app.models.orm import ModelConfig
from app.services.discussion.attachment_scope import prior_attachments, requested_rounds
from tests import test_decision_flow as fixtures
from tests.test_history_compaction import answer, capture, jpeg, user


class ReferenceTests(unittest.TestCase):
    def test_named_versions_current_only_and_broad_follow_ups(self):
        previous = [SimpleNamespace(id=n, filename=name) for n, name in enumerate((
            "报价.txt", "新报价.txt", "报价.txt", "quote.txt", "new-quote.txt", "QUOTE.txt", "photo.jpg"), 1)]
        rounds = {file.id: file.id for file in previous}
        cases = [
            ("只看新报价.txt", None, [2]),
            ("请核对新报价.txt，不看其他文件。", None, [2]),
            ("只看新报价.txt，忽略报价.txt。", "新报价.txt", []),
            ("仅核对报价.txt。", None, [3]),
            ("对比新报价.txt 和 报价.txt", None, [3, 2]),
            ("只看第1轮和第3轮的报价.txt", None, [3, 1]),
            ("对比第一轮和本轮的报价.txt。", "报价.txt", [1]),
            ("只看第10轮的报价.txt", None, []),
            ("比较报价.txt 的历次版本", None, [3, 1]),
            ("比较这轮报价.txt 和上次同名文件", "报价.txt", [3]),
            ("只分析本次附件", "报价.txt", []),
            ("仅看本轮附件，忽略第1轮的报价.txt。", "新报价.txt", []),
            ("仅限本轮上传的文件。", "报价.txt", []),
            ("Only use the current upload.", "quote.txt", []),
            ("Only analyze this upload, ignore the previous quote.txt.", "new-quote.txt", []),
            ("Analyze this image only.", "today.jpg", []),
            ("Read new-quote.txt only, not quote.txt.", None, [5]),
            ("Use only new-quote.txt.", "NEW-QUOTE.txt", []),
            ("Use Quote.TXT.", None, [6]),
            ("Use only Quote.TXT.", "quote.txt", []),
            ("Use only absent-quote.txt.", None, []),
            ("Compare Quote.txt with the previous version.", "quote.txt", [6]),
            ("Compare quote.txt from rounds 4 and 6.", None, [6, 4]),
            ("Only use the file from round 2.", None, [2]),
            ("Compare quote.txt with all other files.", "quote.txt", [6, 4, 7, 5, 3, 2, 1]),
            ("结合报价.txt 和所有文件。", "报价.txt", [3, 1, 7, 6, 5, 4, 2]),
            ("那下一步呢？", None, [7, 6, 5, 4, 3, 2, 1]),
        ]
        for question, upload, want in cases:
            with self.subTest(question=question):
                current = [SimpleNamespace(filename=upload)] if upload else []
                selected = prior_attachments(previous, current, rounds, question, requested_rounds(question))
                self.assertEqual([item.id for item in selected], want)

    def test_separately_numbered_comparison_is_not_a_cross_product_of_filenames_and_rounds(self):
        previous = [SimpleNamespace(id=n, filename=name) for n, name in enumerate(
            ("a.txt", "b.txt", "a.txt", "b.txt"))]
        rounds = {file.id: file.id // 2 + 1 for file in previous}
        for text in ("仅比较第1轮的a.txt和第2轮的b.txt。", "Compare a.txt from round 1 and b.txt from round 2."):
            selected = prior_attachments(previous, [], rounds, text, requested_rounds(text))
            self.assertEqual([item.id for item in selected], [3, 0])


class AttachmentScopeTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.DecisionFlowTests.asyncSetUp
    asyncTearDown = fixtures.DecisionFlowTests.asyncTearDown
    start = fixtures.DecisionFlowTests.start
    saved = fixtures.DecisionFlowTests.saved

    @staticmethod
    def document(key, name, body, message_id=None):
        return ChatAttachment(id=key, filename=name, message_id=message_id, mime_type="text/plain", kind="document",
                              data=body.encode(), text=body, size=len(body.encode()))

    async def test_compressed_follow_up_does_not_reintroduce_a_superseded_file_through_earlier_answers(self):
        calls = []
        async with self.factory() as db:
            (await db.get(ModelConfig, "one")).context_window = 4096
            db.add_all([
                user(1, "预算上限 580 元。" + "核对资料。" * 1600, attachments=[{"id": "old"}, {"id": "snapshot"}]),
                answer(1, "旧文件写着 PRIVATE-PRICE。"),
                user(2, "继续。", attachments=[{"id": "middle"}]),
                answer(2, "历史转述 INDIRECT-PRICE。", context={"included_history_rounds": [1]}),
                user(3, "再议。"), answer(3, "转述 INDIRECT-AGAIN。", context={"included_history_rounds": [2]}),
            ])
            await db.flush()
            db.add_all([self.document("old", "报价.txt", "OLD-PRICE", "u1"),
                        self.document("middle", "新报价.txt", "MIDDLE-PRICE", "u2"),
                        self.document("today", "新报价.txt", "CURRENT-PRICE"),
                        ChatAttachment(id="snapshot", message_id="u1", filename="private.jpg",
                                       mime_type="image/jpeg", kind="image", data=b"invalid", size=7)])
            await db.commit()
        receipt, tasks = await self.start(question="只看新报价.txt 是否超预算。", attachment_ids=["today"])
        with patch("app.routers.single_chat.create_model_client", side_effect=capture(calls)), \
             patch("app.services.discussion.history.history_payloads", side_effect=AssertionError("unselected file")):
            await tasks()
        run, messages, _, _ = await self.saved(receipt)
        self.assertEqual(run.status, "done")
        stats = messages[0].metadata_["context"]
        self.assertEqual(stats["omitted_history_documents"], 2)
        self.assertEqual(stats["omitted_history_images"], 1)
        self.assertIn(1, stats["summarized_history_rounds"])
        self.assertEqual([item["id"] for item in stats["attachments"]], ["today"])
        self.assertIn("预算上限 580 元", str(calls))
        self.assertIn("CURRENT-PRICE", str(calls))
        for key in ("OLD-PRICE", "MIDDLE-PRICE", "PRIVATE-PRICE", "INDIRECT-", "private.jpg"):
            self.assertNotIn(key, str(calls))

    async def test_only_current_image_never_fetches_history_bytes_even_when_transport_has_room(self):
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
        receipt, tasks = await self.start(question="只分析本次附件", attachment_ids=["current"])
        with patch("app.routers.single_chat.create_model_client", side_effect=capture(calls)), \
             patch("app.services.discussion.history.history_payloads", side_effect=AssertionError("unselected image")):
            await tasks()
        run, messages, _, _ = await self.saved(receipt)
        self.assertEqual(run.status, "done")
        self.assertEqual(messages[0].metadata_["context"]["omitted_history_images"], 1)
        self.assertIsInstance(calls[0][1][-1].content[1], Image)
        self.assertNotIn("old.jpg", str(calls))

    async def test_all_discussion_stages_receive_the_requested_versions_in_identifiable_order(self):
        calls = []
        async with self.factory() as db:
            for number in range(1, 4):
                db.add(user(number, "记录报价。", attachments=[{"id": f"doc-{number}"}]))
            await db.flush()
            for number in range(1, 4):
                db.add(self.document(f"doc-{number}", "报价.txt", f"VERSION-{number}", f"u{number}"))
            db.add(self.document("today", "报价.txt", "VERSION-TODAY"))
            await db.commit()
        receipt, tasks = await self.start(mode="discussion", question="对比第1轮和本轮报价.txt。",
                                          model_ids=["one", "two"], attachment_ids=["today"])
        with patch("app.services.discussion.debate_service.create_model_client", side_effect=capture(calls)):
            await tasks()
        run, messages, _, _ = await self.saved(receipt)
        self.assertEqual(run.status, "done")
        self.assertEqual(len(calls), 5)
        for _, items, _ in calls:
            text = str(items)
            self.assertIn("本轮、第1轮", text)
            self.assertLess(text.index("VERSION-TODAY"), text.index("VERSION-1"))
            self.assertNotIn("VERSION-2", text)
            self.assertNotIn("VERSION-3", text)
        for message in messages:
            stats = message.metadata_["context"]
            self.assertEqual([file["id"] for file in stats["attachments"]], ["today", "doc-1"])
            self.assertEqual(stats["omitted_history_documents"], 2)
            self.assertIn(1, stats["included_history_rounds"])
