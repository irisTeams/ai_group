"""One synthesis dispatch, even when its final input is larger than the proposal."""
import unittest
from unittest.mock import patch

from app.models.attachments import ChatAttachment
from app.models.orm import ModelConfig
from app.models.research import EvidenceItem
from app.models.run_budget import BudgetSettings
from app.services.discussion.context import count_tokens, local_encoder
from app.services.discussion.debate_service import DiscussionService
from app.services.discussion.input_context import ContextLimitError, fit_input
from app.services.discussion.review_material import synthesis_sections
from tests import test_decision_flow as fixtures


def long_question():
    # Fits proposal and peer review, but the formatted decision and status
    # packet exceed a 4096-window deployment. Preserve a constraint at the end.
    length = 2110 if local_encoder() is not None else 1000
    return "背景" + " x" * (length // count_tokens(" x")) + " 交付最迟 2027-01-15，不能延期。"


class SynthesisCapacityTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.DecisionFlowTests.asyncSetUp
    asyncTearDown = fixtures.DecisionFlowTests.asyncTearDown
    start = fixtures.DecisionFlowTests.start
    saved = fixtures.DecisionFlowTests.saved

    async def configure(self, *, first=4096, second=32768, limited=False):
        async with self.factory() as db:
            (await db.get(ModelConfig, "one")).context_window = first
            (await db.get(ModelConfig, "two")).context_window = second
            if limited:
                db.add(BudgetSettings(id="default", max_model_calls=5, max_total_tokens=100000))
            await db.commit()

    async def discuss(self, question, reply=None, *, evidence=False, attachments=()):
        calls = []
        receipt, tasks = await self.start(mode="discussion", question=question, model_ids=["one", "two"],
                                          chief_judge_id="one", attachment_ids=list(attachments))
        if evidence:
            async with self.factory() as db:
                db.add(EvidenceItem(id="D0123456789ab", run_id=receipt["run_id"], model_id="shared",
                                    kind="document", title="费用", excerpt="含材料费 120 元。", content_hash="fixture"))
                await db.commit()
        client = fixtures.recording_client(calls, reply or (lambda mid, stage: "先试用。"))
        with patch("app.services.discussion.debate_service.create_model_client", side_effect=client):
            await tasks()
        return calls, *(await self.saved(receipt))

    def assert_switched_once(self, calls, run, messages, events, ledger, question):
        self.assertEqual(run.status, "partial")
        self.assertEqual(run.options["chief_judge_id"], "one")
        self.assertCountEqual([(item["model"], item["stage"]) for item in calls], [
            ("one", "proposal"), ("two", "proposal"), ("one", "review"), ("two", "review"),
            ("two", "aggregation")])
        self.assertTrue(all(question in item["content"] for item in calls))
        self.assertEqual([row.model_id for row in ledger if row.phase == "aggregation"], ["two"])
        summaries = [message for message in messages if message.phase == "aggregation"]
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0].model_id, "two")
        self.assertEqual(summaries[0].metadata_["status"], "complete")
        metadata = summaries[0].metadata_["aggregation_fallback"]
        self.assertEqual(metadata["requested_model_id"], "one")
        self.assertIn("上下文窗口", metadata["reason"])
        for kind in ("start", "complete"):
            emitted = [event for event in events if event["type"] == kind and event.get("phase") == "aggregation"]
            self.assertEqual(len(emitted), 1)
            self.assertEqual(emitted[0]["metadata"]["aggregation_fallback"], metadata)

    async def test_chief_can_propose_and_review_but_final_question_needs_the_other_window(self):
        await self.configure(limited=True)
        question = long_question()
        outcome = await self.discuss(question)
        self.assert_switched_once(*outcome, question)

    async def file_scenario(self, question):
        await self.configure(first=4096 if local_encoder() is not None else 6000, limited=True)
        async with self.factory() as db:
            db.add(ChatAttachment(id="quote", filename="quote.txt", mime_type="text/plain", kind="document",
                                  data=b"PRICE", text="CURRENT-PRICE", size=5))
            await db.commit()
        outcome = await self.discuss(question, attachments=["quote"])
        self.assertTrue(all("CURRENT-PRICE" in item["content"] for item in outcome[0]))
        return outcome

    async def test_short_question_and_file_keep_the_requested_chief(self):
        calls, run, _, _, _ = await self.file_scenario("核对报价。")
        self.assertEqual(run.status, "done")
        self.assertEqual([c["model"] for c in calls if c["stage"] == "aggregation"], ["one"])

    async def test_current_file_is_never_dropped_to_squeeze_synthesis_into_the_chief_window(self):
        question = "核对报价。" + " x" * 96
        outcome = await self.file_scenario(question)
        self.assert_switched_once(*outcome, question)

    async def test_large_window_without_a_completed_proposal_is_ineligible(self):
        await self.configure(limited=True)

        def reject(mid, stage):
            if mid == "two" and stage == "proposal":
                raise RuntimeError("模拟提案阶段失败。")
            return "先试用。"

        calls, run, messages, _, ledger = await self.discuss(long_question(), reject)
        self.assertEqual(run.status, "failed")
        self.assertFalse(any(item["stage"] == "aggregation" for item in calls))
        self.assertFalse(any(row.phase == "aggregation" and row.status != "blocked" for row in ledger))
        self.assertEqual([m.model_id for m in messages if m.phase == "aggregation"], ["one"])

    async def test_shorter_json_request_keeps_the_requested_chief(self):
        if local_encoder() is None:
            self.skipTest("This boundary is calibrated for the desktop tokenizer.")
        await self.configure()
        question = '请审阅这些记录。' + ' {"a":"b"}' * 367 + " 不得超过 700 元。"
        calls, run, _, _, _ = await self.discuss(question)
        self.assertEqual(run.status, "done")
        self.assertEqual([c["model"] for c in calls if c["stage"] == "aggregation"], ["one"])
        self.assertTrue(all(question in item["content"] for item in calls))

    async def test_json_escaping_can_exceed_only_the_serialized_synthesis_window(self):
        if local_encoder() is None:
            self.skipTest("This boundary is calibrated for the desktop tokenizer.")
        await self.configure()
        question = '请审阅这些记录。' + ' {"a":"b"}' * 381 + " 不得超过 700 元。"
        checked = []
        from app.services.discussion.budget import MeteredClient
        original = MeteredClient.check_window

        def observe(client, messages, limit):
            try:
                return original(client, messages, limit)
            except ContextLimitError:
                if client.phase != "session_title":
                    checked.append((client.model_id, client.phase))
                raise

        with patch.object(MeteredClient, "check_window", observe):
            outcome = await self.discuss(question)
        self.assertEqual(checked, [("one", "aggregation")])
        self.assert_switched_once(*outcome, question)

    async def test_context_error_from_provider_after_dispatch_never_tries_a_second_chief(self):
        await self.configure()

        def reject(mid, stage):
            if stage == "aggregation":
                raise ContextLimitError("服务商拒绝了已发送的消息。")
            return "优先试用。"

        calls, run, messages, _, ledger = await self.discuss("比较试用方案。", reject)
        self.assertEqual(run.status, "failed")
        self.assertEqual([row["model"] for row in calls if row["stage"] == "aggregation"], ["one"])
        self.assertEqual([row.model_id for row in ledger if row.phase == "aggregation"], ["one"])
        self.assertEqual([m.metadata_["status"] for m in messages if m.phase == "aggregation"], ["failed"])

    async def test_no_window_fits_leaves_one_explanatory_failure_and_no_remote_synthesis(self):
        await self.configure(second=4096)
        calls, run, messages, _, ledger = await self.discuss(long_question())
        self.assertEqual(run.status, "failed")
        self.assertEqual(sum(item["stage"] == "proposal" for item in calls), 2)
        self.assertFalse(any(item["stage"] == "aggregation" for item in calls))
        self.assertFalse(any(row.phase == "aggregation" and row.status != "blocked" for row in ledger))
        errors = [m.metadata_["error_code"] for m in messages if m.phase == "aggregation"]
        self.assertEqual(errors, ["context_limit"])

    async def test_stop_after_primary_preflight_prevents_any_replacement_dispatch(self):
        await self.configure()
        original = DiscussionService._call_agent

        async def stop_at_barrier(service, **kwargs):
            outcome = await original(service, **kwargs)
            if outcome["status"] == "preflight_too_large":
                service.cancel_session(kwargs["session_id"], service.run_id)
            return outcome

        with patch.object(DiscussionService, "_call_agent", stop_at_barrier):
            calls, run, _, _, ledger = await self.discuss(long_question())
        self.assertEqual(run.status, "cancelled")
        self.assertFalse(any(item["stage"] == "aggregation" for item in calls))
        self.assertFalse(any(row.phase == "aggregation" for row in ledger))

    async def check_open_question(self, *, limited):
        await self.configure(limited=limited)
        objection = "材料费不退，是否仍可在预算内试用？"

        def reply(mid, stage):
            if stage == "proposal":
                return "[P2-C1|建议] 可先试用。" if mid == "two" else "[P1-C1|建议] 先确认退款条件。"
            if stage == "review" and mid == "one":
                return ("比较过程。\n" * 470 + f"[质疑 P2-C1] {objection}\n"
                        + "[质疑 P9-C6] 伪造的费用。\n" + "其他说明。\n" * 470)
            if stage == "response":
                return "[回应 P2-C1|待核实] 缺少退款条款。"
            return "先确认退款条件。"

        calls, run, messages, _, _ = await self.discuss("试用需付款，我最多能花 100 元。", reply)
        key = "unanswered_claim_ids" if limited else "pending_verification_claim_ids"
        self.assertEqual(run.stats["deliberation"][key], ["P2-C1"])
        chief, = [call for call in calls if call["stage"] == "aggregation"]
        answer, = [msg for msg in messages if msg.phase == "aggregation"]
        self.assertGreater(answer.metadata_["context"]["compressed_discussion_sections"], 0)
        self.assertEqual(chief["model"], "one")
        self.assertEqual(chief["content"].count(f"[质疑 P2-C1] {objection}"), 1)
        self.assertNotIn("伪造的费用", chief["content"])
        self.assertNotIn("P9-C6", chief["content"])
        self.assertIn("未解决的质疑", chief["content"])

    async def test_unanswered_objection_survives_long_review_when_response_budget_is_zero(self):
        await self.check_open_question(limited=True)

    async def test_verification_pending_keeps_the_question_as_well_as_the_id(self):
        await self.check_open_question(limited=False)

    async def test_middle_corrections_survive_compression_and_invalid_withdrawal_never_supersedes(self):
        await self.configure()

        def reply(mid, stage):
            if stage == "proposal":
                return ("[P2-C1|建议] 立即付费。\n[P2-C2|事实] 总价为 90 元。" if mid == "two"
                        else "[P1-C1|建议] 先核对完整报价。")
            if stage == "review":
                return ("[质疑 P2-C1] 现在付费是否合适？\n[质疑 P2-C2] 是否漏算材料费？"
                        if mid == "one" else "需要完整报价。")
            if stage == "response":
                return ("背景说明。\n" * 370
                        + "[回应 P2-C1|撤回] 暂停付款，改为试用。\n"
                        + "[回应 P2-C2|修订] 含材料费 120 元。[D0123456789ab]\n"
                        + "[回应 P1-C1|撤回] 越权处置。\n"
                        + "补充说明。\n" * 370)
            return "总价已超预算，应先试用。"

        calls, run, messages, _, ledger = await self.discuss("总预算 100 元，是否付费？", reply, evidence=True)
        self.assertEqual(run.status, "done")
        self.assertEqual([row.model_id for row in ledger if row.phase == "aggregation"], ["one"])
        protocol = run.stats["deliberation"]
        self.assertEqual(protocol["withdrawn_claim_ids"], ["P2-C1"])
        self.assertEqual(protocol["revised_claim_ids"], ["P2-C2"])
        chief = next(row for row in calls if row["stage"] == "aggregation")
        message = next(row for row in messages if row.phase == "aggregation")
        self.assertNotIn("aggregation_fallback", message.metadata_)
        self.assertGreater(message.metadata_["context"]["compressed_discussion_sections"], 0)
        for phrase in ('"withdrawn_claim_ids": ["P2-C1"]', '"revised_claim_ids": ["P2-C2"]',
                       "[回应 P2-C1|撤回] 暂停付款，改为试用。",
                       "[回应 P2-C2|修订] 含材料费 120 元。[D0123456789ab]"):
            self.assertEqual(chief["content"].count(phrase), 1)
        self.assertNotIn("[回应 P1-C1|撤回]", chief["content"])


class CorrectionBudgetTests(unittest.TestCase):
    def test_very_long_corrections_do_not_erase_the_concise_one_in_the_middle(self):
        items = [{"claim_id": f"P1-C{i}", "disposition": "修订", "text": body} for i, body in enumerate(
            ("第一项更正。" * 500, "含材料费 120 元。[D0123456789ab]", "第三项更正。" * 500), 1)]
        raw = "\n".join(f"[回应 {item['claim_id']}|修订] {item['text']}" for item in items)
        sections, corrections, objections = synthesis_sections(
            [{"model_id": "one", "model_name": "主模型", "phase": "debate", "content": raw,
              "discussion": {"kind": "response", "responses": items}}], {"one": "P1"}, set())
        self.assertEqual(objections, {})
        current, _, _, stats = fit_input(
            context_window=4096, system_prompt="", question="费用如何？", history=[], sources=[],
            max_input_tokens=850, discussion_sections=sections, correction_sections=corrections)
        self.assertIn("[回应 P1-C2|修订] 含材料费 120 元。[来源未核实]", current)
        self.assertNotIn("D0123456789ab", current)
        self.assertLessEqual(stats["estimated_input_tokens"], 850)
        self.assertEqual(stats["compressed_discussion_sections"], 1)
