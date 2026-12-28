"""Exercise claim-linked review and bounded author responses with real AutoGen agents."""
import re
import unittest
from unittest.mock import patch

from autogen_ext.models.replay import ReplayChatCompletionClient
from autogen_core.models import CreateResult, RequestUsage
from sqlalchemy import select

from app.models.orm import SessionMessage
from app.models.research import EvidenceItem, ResearchRun, RunEvent
from app.services.discussion.claims import extract_claims, extract_links
from app.services.discussion.debate_service import DiscussionService
from tests import test_runs as fixtures


class ClaimParsingTests(unittest.TestCase):
    def test_no_claims_in_examples_duplicates_or_another_authors_prefix(self):
        content = """```text
[P1-C1|事实] 代码示例
```
[P2-C1|事实] 不是自己的编号
[P1-C1|事实] 已公开的费用 [D0123456789ab] [Wffffffffffff]
[P1-C1|推断] 重复覆盖
[P1-C2|推断] 仍需要核查
"""
        claims = extract_claims(content, "P1", {"D0123456789ab"})
        self.assertEqual([item["id"] for item in claims], ["P1-C1", "P1-C2"])
        self.assertEqual(claims[0]["source_ids"], ["D0123456789ab"])
        self.assertNotIn("覆盖", claims[0]["text"])

    def test_only_real_targets_schedule_a_response_and_review_has_a_limit(self):
        targets = [{"id": f"P2-C{index}", "message_id": "proposal", "model_id": "two"}
                   for index in range(1, 7)]
        result = extract_links("\n".join(f"[质疑 P2-C{index}] 需要证据" for index in range(1, 7))
                               + "\n[质疑 P1-C1] 自己的主张\n[质疑 P9-C1] 臆造", targets)
        self.assertEqual(len(result["challenges"]), 3)
        self.assertEqual(result["invalid_references"], ["P1-C1", "P9-C1"])
        self.assertTrue(all(item["author_id"] == "two" for item in result["challenges"]))

    def test_distinct_objections_to_same_claim_survive_without_bypassing_three_item_limit(self):
        targets = [{"id": f"P2-C{index}", "message_id": "proposal", "model_id": "two"}
                   for index in range(1, 4)]
        review = """[质疑 P2-C1] 是否存在答疑服务？
[质疑 P2-C1] 是否存在答疑服务？
[质疑 P2-C1] 答疑时间是否超过每周剩余额度？
[质疑 P2-C2] 费用是否包含材料？
[质疑 P2-C3] 第四项不应进入已达上限的清单
[质疑 P9-C1] 不存在的主张
"""
        parsed = extract_links(review, targets)
        self.assertEqual([item["claim_id"] for item in parsed["challenges"]], ["P2-C1", "P2-C1", "P2-C2"])
        self.assertEqual([item["text"] for item in parsed["challenges"]],
                         ["是否存在答疑服务？", "答疑时间是否超过每周剩余额度？", "费用是否包含材料？"])
        self.assertEqual(parsed["invalid_references"], ["P9-C1"])

    def test_response_disposition_remains_one_per_claim(self):
        targets = [{"id": "P1-C1", "message_id": "own-proposal", "model_id": "one", "review_message_ids": ["review"]}]
        parsed = extract_links("[回应 P1-C1|修订] 合并处理两项质疑\n[回应 P1-C1|保留] 不应覆盖首次处置", targets, response=True)
        self.assertEqual(len(parsed["responses"]), 1)
        self.assertEqual(parsed["responses"][0]["disposition"], "修订")


class DeliberationTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.RunReliabilityTests.asyncSetUp
    asyncTearDown = fixtures.RunReliabilityTests.asyncTearDown
    start = fixtures.RunReliabilityTests.start

    async def run_case(self, limit=3, response_mode="valid", challenges=True, repeated_claim=False, stopped_kind=None):
        receipt, tasks = await self.start(mode="discussion", question="总费用不得超过 100 元。", max_response_models=limit)
        async with self.factory() as db:
            db.add(EvidenceItem(id="D0123456789ab", run_id=receipt["run_id"], model_id="shared",
                kind="document", title="收费说明", excerpt="决定性证据：另收 30 元材料费。", content_hash="fixture"))
            await db.commit()
        captured = []

        class Client(ReplayChatCompletionClient):
            def __init__(self, model):
                super().__init__(["placeholder"] * 8)
                self.model_id = model.id

            async def create_stream(self, messages, **kwargs):
                system = messages[0].content
                text = "\n".join(message.content for message in messages if isinstance(message.content, str))
                if "唯一一次作者回应" in system:
                    kind = "response"
                    own = "P1-C1" if self.model_id == "one" else "P2-C1"
                    reply = f"[回应 {own}|修订] 加上材料费后超过预算，改用免费方案 [D0123456789ab]"
                    if response_mode == "unstructured":
                        reply = "我同意需要再调查。"
                    elif response_mode == "failure":
                        raise RuntimeError("simulated response failure")
                    elif response_mode == "cancel":
                        DiscussionService.cancel_session("session", receipt["run_id"])
                elif "「提案层」" in system:
                    kind = "proposal"
                    prefix = re.search(r"\[(P\d+)-C1\|事实\]", system)[1]
                    reply = "开头说明。\n" + "背景描述。" * 120 + "\n决定性证据：另收 30 元材料费。\n" + "补充说明。" * 120
                    reply += f"\n[{prefix}-C1|事实] 课程基础费用为 90 元 [D0123456789ab]"
                elif "「辩论层」" in system:
                    kind = "review"
                    other = "P2-C1" if self.model_id == "one" else "P1-C1"
                    reply = f"[质疑 {other}] 材料费是否导致超过 100 元的约束？ [D0123456789ab]" if challenges else "没有关键质疑。"
                    if challenges and repeated_claim:
                        reply += f"\n[质疑 {other}] 每周答疑时间是否另计，且超过可用时间？"
                        reply += f"\n[质疑 {other}] 每周答疑时间是否另计，且超过可用时间？"
                else:
                    kind = "aggregation"
                    reply = "材料费会导致超支，建议免费方案。证据缺口仍需核实 [D0123456789ab]"
                captured.append({"model": self.model_id, "kind": kind, "input": text})
                stopped = kind == stopped_kind and self.model_id == "one"
                if stopped:
                    reply = "INCOMPLETE-ONLY-BODY\n" + reply
                # Replay's word stream normalizes whitespace; a provider stream
                # preserves the line boundaries used by the text protocol.
                for offset in range(0, len(reply), 200):
                    yield reply[offset:offset + 200]
                yield CreateResult(content=reply, finish_reason="content_filter" if stopped else "stop", cached=False,
                                   usage=RequestUsage(prompt_tokens=300, completion_tokens=100))

        with patch("app.services.discussion.debate_service.create_model_client", side_effect=Client):
            await tasks()
        async with self.factory() as db:
            run = await db.get(ResearchRun, receipt["run_id"])
            messages = list((await db.scalars(select(SessionMessage).where(SessionMessage.type == "ai"))).all())
            events = list((await db.scalars(select(RunEvent).where(RunEvent.run_id == run.id))).all())
            return run, messages, captured, events

    async def check_provider_stopped_stage(self, kind):
        run, messages, inputs, events = await self.run_case(stopped_kind=kind)
        self.assertEqual(run.status, "failed" if kind == "aggregation" else "partial")
        self.assertEqual(run.options["model_response_protocol_version"], 2)
        failed = next(message for message in messages if message.metadata_.get("finish_reason") == "content_filter")
        self.assertEqual(failed.metadata_["status"], "failed")
        self.assertIn("INCOMPLETE-ONLY-BODY", failed.content)
        # The incomplete stage stays visible but is not used by peers or chief.
        self.assertNotIn("INCOMPLETE-ONLY-BODY", "\n".join(call["input"] for call in inputs))
        self.assertEqual(len(inputs), len({(call["model"], call["kind"]) for call in inputs}))
        event = next(event for event in events if event.payload.get("msg_id") == failed.id
                     and event.payload["type"] == "error")
        self.assertEqual(event.payload["content"], failed.content)
        self.assertEqual(event.payload["metadata"]["finish_reason"], "content_filter")
        if kind == "response":
            self.assertIn("P1-C1", run.stats["deliberation"]["unanswered_claim_ids"])
        if kind == "review":
            self.assertNotIn("P2-C1", [item["claim_id"] for item in run.stats["deliberation"]["challenges"]])

    async def test_filtered_proposal_is_not_given_to_peers(self):
        await self.check_provider_stopped_stage("proposal")

    async def test_filtered_review_cannot_trigger_author_response(self):
        await self.check_provider_stopped_stage("review")

    async def test_filtered_response_does_not_resolve_challenge(self):
        await self.check_provider_stopped_stage("response")

    async def test_filtered_aggregation_does_not_finish_run_successfully(self):
        await self.check_provider_stopped_stage("aggregation")

    async def test_same_claim_objections_reach_author_inputs_and_persist_without_extra_calls(self):
        run, messages, inputs, events = await self.run_case(repeated_claim=True)
        self.assertEqual(run.status, "done")
        self.assertEqual(run.options["discussion_protocol_version"], 2)
        self.assertEqual(len(inputs), 7)
        reviews = [message for message in messages if (message.metadata_ or {}).get("discussion", {}).get("kind") == "review"]
        self.assertEqual(len(reviews), 2)
        for message in reviews:
            saved = message.metadata_["discussion"]["challenges"]
            self.assertEqual(message.metadata_["discussion"]["protocol_version"], 2)
            self.assertEqual(len(saved), 2)
            self.assertEqual(saved[0]["claim_id"], saved[1]["claim_id"])
            complete = next(event for event in events if event.payload.get("msg_id") == message.id and event.payload["type"] == "complete")
            self.assertEqual(complete.payload["metadata"]["discussion"]["challenges"], saved)
        authors = [call for call in inputs if call["kind"] == "response"]
        self.assertEqual(len(authors), 2)
        for call in authors:
            self.assertIn("材料费是否导致超过 100 元的约束", call["input"])
            self.assertEqual(call["input"].count("每周答疑时间是否另计，且超过可用时间？"), 1)
        self.assertEqual(len(run.stats["deliberation"]["challenges"]), 4)
        self.assertEqual(run.stats["deliberation"]["protocol_version"], 2)
        self.assertEqual(run.stats["deliberation"]["unanswered_claim_ids"], [])

    async def test_first_reviewer_can_respond_to_later_challenge_and_records_survive_reload(self):
        run, messages, inputs, events = await self.run_case()
        self.assertEqual(run.status, "done")
        self.assertEqual(len(inputs), 7)
        for call in inputs:
            self.assertIn("总费用不得超过 100 元", call["input"])
            if call["kind"] != "proposal":
                self.assertIn("决定性证据：另收 30 元材料费", call["input"])
        responses = [message for message in messages if (message.metadata_ or {}).get("discussion", {}).get("kind") == "response"]
        self.assertEqual(len(responses), 2)
        by_id = {message.id: message for message in messages}
        for response in responses:
            link = response.metadata_["discussion"]["responses"][0]
            self.assertEqual(link["author_id"], response.model_id)
            self.assertEqual(by_id[link["proposal_message_id"]].model_id, response.model_id)
            self.assertEqual(link["review_message_ids"], [response.reply_to])
            self.assertNotEqual(by_id[response.reply_to].model_id, response.model_id)
            saved_events = [event.payload for event in events if event.payload.get("msg_id") == response.id and event.payload["type"] == "complete"]
            self.assertEqual(saved_events[0]["metadata"], response.metadata_)
        self.assertEqual(run.stats["deliberation"]["unanswered_claim_ids"], [])
        aggregation = next(item["input"] for item in inputs if item["kind"] == "aggregation")
        self.assertIn("作者回应", aggregation)
        self.assertIn("改用免费方案", aggregation)
        self.assertIn("回应不等于事实核验", aggregation)

    async def test_budget_skips_are_visible_to_aggregation_and_never_recurse(self):
        run, _, inputs, _ = await self.run_case(limit=1)
        stats = run.stats["deliberation"]
        self.assertEqual(stats["response_models_attempted"], ["one"])
        self.assertEqual(stats["budget_skipped_claim_ids"], ["P2-C1"])
        self.assertEqual(stats["unanswered_claim_ids"], ["P2-C1"])
        self.assertEqual(sum(item["kind"] == "response" for item in inputs), 1)
        self.assertIn('"budget_skipped_claim_ids": ["P2-C1"]', inputs[-1]["input"])

    async def test_no_critical_challenge_means_no_additional_model_calls(self):
        run, _, inputs, _ = await self.run_case(challenges=False)
        self.assertEqual(len(inputs), 5)
        self.assertEqual(run.stats["deliberation"]["response_models_attempted"], [])

    async def test_zero_response_budget_preserves_unanswered_challenges(self):
        run, _, inputs, _ = await self.run_case(limit=0)
        self.assertEqual(len(inputs), 5)
        self.assertEqual(run.stats["deliberation"]["response_models_attempted"], [])
        self.assertCountEqual(run.stats["deliberation"]["budget_skipped_claim_ids"], ["P1-C1", "P2-C1"])
        self.assertCountEqual(run.stats["deliberation"]["unanswered_claim_ids"], ["P1-C1", "P2-C1"])

    async def test_unstructured_response_is_not_falsely_marked_answered(self):
        run, _, _, _ = await self.run_case(response_mode="unstructured")
        self.assertCountEqual(run.stats["deliberation"]["unanswered_claim_ids"], ["P1-C1", "P2-C1"])

    async def test_response_failure_keeps_original_answers_and_marks_partial(self):
        run, messages, _, events = await self.run_case(response_mode="failure")
        self.assertEqual(run.status, "partial")
        self.assertEqual(sum(message.metadata_["status"] == "failed" for message in messages), 2)
        for message in messages:
            if message.metadata_["status"] == "failed":
                self.assertEqual(message.metadata_["discussion"]["kind"], "response")
                error_event = next(event.payload for event in events
                    if event.payload.get("msg_id") == message.id and event.payload["type"] == "error")
                self.assertEqual(error_event["metadata"]["discussion"]["kind"], "response")
        self.assertCountEqual(run.stats["deliberation"]["unanswered_claim_ids"], ["P1-C1", "P2-C1"])

    async def test_cancellation_in_response_prevents_remaining_calls(self):
        run, _, inputs, _ = await self.run_case(response_mode="cancel")
        self.assertEqual(run.status, "cancelled")
        self.assertEqual(sum(item["kind"] == "response" for item in inputs), 1)
        self.assertFalse(any(item["kind"] == "aggregation" for item in inputs))


if __name__ == "__main__":
    unittest.main()
