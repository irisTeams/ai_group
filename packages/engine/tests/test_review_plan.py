"""Coverage, evidence and question delivery through the same routes as the two clients."""
from itertools import combinations, permutations
from random import Random
import re
import unittest
from unittest.mock import patch

from app.models.orm import ModelConfig
from app.models.research import EvidenceItem
from app.services.discussion.claims import discussion_metadata
from app.services.discussion.input_context import fit_input
from app.services.discussion.review_plan import (
    _minimum_cost_columns, evidence_groups, plan_responses, plan_reviews,
)
from tests import test_decision_flow as scenario


def proposal(mid, text, *source_ids, kind="事实"):
    claim = {"id": f"P{mid}-C1", "model_id": mid, "text": text,
             "kind": kind, "source_ids": list(source_ids)}
    return {"model_id": mid, "discussion": {"claims": [claim]}}


class AssignmentTests(unittest.TestCase):
    def test_all_subsets_of_up_to_eight_clients_preserve_coverage_without_self_review(self):
        for size in range(1, 9):
            reviewers = [str(i) for i in range(size)]
            for count in range(1, size + 1):
                for authors in combinations(reviewers, count):
                    proposals = [proposal(mid, f"费用 {int(mid) % 3 + 1} 万元") for mid in authors]
                    plan = plan_reviews(reviewers, proposals, {})
                    self.assertEqual(plan_reviews(reviewers, proposals, {}), plan)
                    self.assertEqual(len(plan), size - int(count == 1))
                    self.assertEqual(len({item.reviewer_id for item in plan}), len(plan))
                    self.assertEqual({item.target_id for item in plan}, set(authors) if size > 1 else set())
                    self.assertTrue(all(item.reviewer_id != item.target_id for item in plan))

    def test_optimizer_agrees_with_every_possible_assignment_on_small_matrices(self):
        rng = Random(3519)
        for size in range(1, 7):
            for rows in range(1, size + 1):
                for _ in range(6):
                    costs = [[rng.randrange(-10, 9) for _ in range(size)] for _ in range(rows)]
                    def total(assignment):
                        return sum(row[index] for row, index in zip(costs, assignment))
                    assigned = _minimum_cost_columns(costs)
                    self.assertEqual(len(set(assigned)), rows)
                    self.assertEqual(total(assigned), min(map(total, permutations(range(size), rows))))

    def test_thirty_peers_with_equal_proposals_retain_the_schedule(self):
        ids = [f"{i}" for i in range(1, 31)]
        proposals = [proposal(mid, "费用 0.12 万元" if i % 2 else "费用 1200 元") for i, mid in enumerate(ids)]
        plan = plan_reviews(ids, proposals, {})
        self.assertEqual([item.target_id for item in plan], ids[1:] + ids[:1])
        self.assertEqual({item.focus for item in plan}, {"assumptions"})

    def test_equal_pairs_and_reply_priority_rotate_by_turn_without_reversing_evidence(self):
        ids = list("123456")
        proposals = [proposal(mid, "先试用。", kind="建议") for mid in ids]
        pairs = set()
        for turn in range(1, len(ids)):
            plan = plan_reviews(ids, proposals, {}, round_number=turn)
            pairs.update((item.reviewer_id, item.target_id) for item in plan)
        self.assertEqual(pairs, set(permutations(ids, 2)))

        claims = [p["discussion"]["claims"][0] for p in proposals]
        questions = [{"claim_id": claim["id"], "text": "有试用期吗？", "review_message_id": f"r-{index}",
                      "source_ids": ["Daaa"] if index == 5 else []} for index, claim in enumerate(claims)]
        for turn in range(1, 11):
            first, second, *_ = plan_responses(claims, questions, {"Daaa": "price-list"}, round_number=turn)
            self.assertEqual(first.author_id, ids[-1])
            self.assertEqual(second.author_id, ids[(turn - 1) % 5])

    def test_explicit_alternatives_and_independent_sources_change_the_pairs(self):
        ids = list("1234")
        groups = evidence_groups([
            {"id": "a", "url": "https://EXAMPLE.org/catalog?utm_medium=one", "excerpt": "加收材料费"},
            {"id": "b", "url": "https://example.org/catalog#price", "excerpt": "加收材料费及邮费"},
            {"id": "c", "url": "https://mirror.invalid/post", "excerpt": "加收材料费"},
            {"id": "d", "url": "https://mirror.invalid/post?utm_campaign=two", "excerpt": "其他段落"},
            {"id": "e", "kind": "document", "locator": {"doc_id": "fee"}, "excerpt": "报名须知"},
            {"id": "f", "kind": "document", "locator": {"doc_id": "fee"}, "excerpt": "收费表"},
        ])
        self.assertEqual(len({groups[key] for key in "abcd"}), 1)
        self.assertNotEqual(groups["a"], groups["e"])
        self.assertEqual(groups["e"], groups["f"])
        cases = [
            ("options", [proposal(mid, "选择方案" + ("甲" if mid in "12" else "乙"), kind="建议") for mid in ids]),
            ("sources", [proposal(mid, "请复核费用", key) for mid, key in zip(ids, "acef")]),
            ("quantities", [proposal(mid, "预计 80%" if mid in "12" else "预计 ９０％") for mid in ids]),
        ]
        for focus, items in cases:
            plan = plan_reviews(ids, items, groups)
            self.assertEqual({item.focus for item in plan}, {focus})
            self.assertTrue(all((item.reviewer_id in "12") != (item.target_id in "12") for item in plan))

    def test_unseen_or_repeated_citations_cannot_win_a_reply_slot(self):
        targets = [proposal(mid, "上限 100 元", "Daaaaaaaaaaaa")["discussion"]["claims"][0] for mid in "12"]
        for claim in targets:
            claim["message_id"] = "record-" + claim["model_id"]
        context = {"kind": "review", "targets": targets, "review_target_model_id": "1"}
        sources = [{"id": "Daaaaaaaaaaaa"}, {"id": "Dbbbbbbbbbbbb"}]
        raw = "[质疑 P1-C1] 核对时效 [Dffffffffffff] [Dbbbbbbbbbbbb]\n[质疑 P2-C1] 合计 120 元，应计入附加项。"
        parsed = discussion_metadata(raw, context, sources)["challenges"]
        self.assertEqual(parsed[0]["source_ids"], ["Dbbbbbbbbbbbb"])
        repeated = [{**parsed[0], "review_message_id": f"review-{index}"} for index in range(8)]
        changes = repeated + [{**parsed[1], "review_message_id": "independent"}]
        same_origin = {item["id"]: "same-page" for item in sources}
        first, second = plan_responses(targets, changes, same_origin)
        self.assertEqual((first.author_id, first.priority), ("2", "quantities"))
        self.assertEqual(len(second.objections), 1)
        self.assertEqual(len(second.targets[0]["review_message_ids"]), 8)

    def test_primary_argument_and_high_priority_packets_survive_tight_windows(self):
        sections = ["【P4 · 重点审阅】\n> [P4-C1|事实] 120 元\n" + "Calculation. " * 900] + ["对照" * 900] * 9
        prompt, _, _, stats = fit_input(context_window=4096, system_prompt="Review.", question="Audit.",
            sources=[], history=[], reserved_output_tokens=1024, discussion_sections=sections, primary_review=True,
            discussion_references={"P4-C1": (0, "> [P4-C1|事实] 120 元")})
        self.assertEqual(stats["visible_claim_ids"], ["P4-C1"])
        self.assertGreater(prompt.count("Calculation."), 40)
        self.assertGreater(stats["compressed_discussion_sections"], 0)
        self.assertLessEqual(stats["estimated_input_tokens"] + 1024, int(.85 * 4096))


class ReviewFlowTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = scenario.DecisionFlowTests.asyncSetUp
    asyncTearDown = scenario.DecisionFlowTests.asyncTearDown
    saved = scenario.DecisionFlowTests.saved
    start = scenario.DecisionFlowTests.start

    async def test_disagreement_across_four_seats_and_last_author_wins_only_reply_slot(self):
        ids = ["one", "two", "three", "four"]
        async with self.factory() as db:
            for mid in ids[2:]:
                db.add(ModelConfig(id=mid, name=mid, model_name="mock", provider_id="provider", api_key="fixture",
                                   context_window=32768))
            await db.commit()
        receipt, tasks = await self.start(mode="discussion", model_ids=ids, max_response_models=1,
                                          question="总费用不能超过 100 元，是否可以报名？")
        async with self.factory() as db:
            db.add(EvidenceItem(id="D001122334455", run_id=receipt["run_id"], model_id="shared",
                kind="document", title="减免条件", excerpt="周日可减免 30 元。", content_hash="fixture"))
            await db.commit()
        calls = []

        def reply(mid, stage):
            seat = ids.index(mid) + 1
            if stage == "proposal":
                return f"理由-{seat}\n[P{seat}-C1|事实] 总费用为 {90 if seat <= 2 else 120} 元。"
            if stage == "review":
                target = int(re.search(r"审阅 P(\d+) 的提案", calls[-1]["system"])[1])
                text = f"[质疑 P{target}-C1] "
                if target == 4:
                    return text + "周日减免是否适用？ [D001122334455]\n[质疑 P1-C1] 核对金额。"
                return text + "核对金额。"
            if stage == "response":
                return f"[回应 P{seat}-C1|修订] 周日为 90 元，其他日期超出预算。 [D001122334455]"
            return "请先核实周日的优惠条件。 [D001122334455]"

        with patch("app.services.discussion.debate_service.create_model_client",
                   side_effect=scenario.recording_client(calls, reply)):
            await tasks()
        run, messages, _, ledger = await self.saved(receipt)
        self.assertEqual(run.status, "done")
        self.assertEqual(len(calls), 10)
        self.assertEqual(sum(row.phase in ("proposal", "review", "response", "aggregation") for row in ledger), 10)
        self.assertEqual(run.options["review_schedule"], "cross-review-v1")
        data = run.stats["deliberation"]
        self.assertEqual(data["response_models_attempted"], ["four"])
        self.assertEqual(data["response_priorities"][0]["reason"], "additional_source")
        self.assertEqual(data["revised_claim_ids"], ["P4-C1"])
        self.assertEqual(data["unreviewed_model_ids"], [])
        self.assertCountEqual(data["budget_skipped_claim_ids"], ["P1-C1", "P2-C1", "P3-C1"])
        self.assertCountEqual(data["unanswered_claim_ids"], data["budget_skipped_claim_ids"])
        self.assertCountEqual((item["target_id"] for item in data["review_assignments"]), ids)
        for assignment in data["review_assignments"]:
            self.assertTrue(assignment["completed"])
            self.assertEqual(assignment["focus"], "quantities")
            reviewer, target = assignment["reviewer_id"], assignment["target_id"]
            self.assertNotEqual(ids.index(reviewer) // 2, ids.index(target) // 2)
            call = next(item for item in calls if item["stage"] == "review" and item["model"] == reviewer)
            self.assertIn("计量单位", call["system"])
            self.assertIn(f"理由-{ids.index(target) + 1}", call["content"])
            self.assertNotIn("[质疑", call["content"])
        self.assertIn("周日为 90 元", calls[-1]["content"])
        self.assertIn("核对金额", calls[-1]["content"])
        reviews = [m for m in messages if m.metadata_.get("discussion", {}).get("kind") == "review"]
        self.assertEqual([m.metadata_["discussion"]["review_focus"] for m in reviews], ["quantities"] * 4)

    async def test_failed_review_is_reported_to_the_synthesizer(self):
        calls = []
        receipt, tasks = await self.start(mode="discussion", max_response_models=1, question="是否参加？")

        def reply(mid, stage):
            if stage == "proposal":
                return f"[P{1 if mid == 'one' else 2}-C1|推断] 优先参加。"
            if stage == "review" and mid == "two":
                raise RuntimeError("simulated interrupted review")
            return "已检查。"

        with patch("app.services.discussion.debate_service.create_model_client",
                   side_effect=scenario.recording_client(calls, reply)):
            await tasks()
        run, _, _, _ = await self.saved(receipt)
        self.assertEqual(run.status, "partial")
        self.assertEqual(run.stats["deliberation"]["unreviewed_model_ids"], ["one"])
        self.assertEqual(run.stats["deliberation"]["review_count"], 1)
        self.assertIn("没有完成重点审阅的提案：P1", calls[-1]["content"])
        self.assertNotIn("simulated interrupted review", calls[-1]["content"])
