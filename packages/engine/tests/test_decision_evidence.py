"""Exact evidence quotas and cross-review source identity without network or models."""
import json
import unittest

from app.services.discussion.context import count_tokens
from app.services.discussion.evidence_allocation import fit_evidence
from app.services.discussion.input_context import fit_input
from app.services.web_search.research import evidence_context


def web_records():
    return [{"id": f"W{index:012x}", "kind": "web", "model_id": f"model-{index // 18}",
             "title": f"Official evidence {index}", "url": f"https://example.invalid/{index}",
             "locator": {"provider": "PRIVATE-TRANSPORT"},
             "excerpt": "Verified operating requirement for cost analysis. " * 100}
            for index in range(105)]


class DecisionEvidenceTests(unittest.TestCase):
    def test_model_receives_locations_without_local_record_keys(self):
        original = [
            {"kind": "document", "id": "D000000000001", "title": "简章", "excerpt": "报名须知",
             "retrieved_at": "PRIVATE-DATE", "locator": {"doc_id": "PRIVATE-DOC", "kb_id": "PRIVATE-KB",
             "position": {"page": 2, "section": "学费", "path": "PRIVATE-PATH"}, "retrieval_rank": 2}},
            {"kind": "history", "id": "H000000000001", "title": "历史消息", "excerpt": "限价 120 元",
             "locator": {"session_id": "PRIVATE-SESSION", "message_id": "PRIVATE-ID", "role": "user", "round": 7}},
        ]
        selected, text = fit_evidence(original, 4096)
        self.assertNotIn("PRIVATE-", text)
        records = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
        self.assertEqual(records[0]["locator"], {"page": 2, "section": "学费"})
        self.assertEqual(records[1]["locator"], {"round": 7, "role": "user"})
        self.assertEqual(selected[0]["locator"]["doc_id"], "PRIVATE-DOC")
        self.assertEqual(selected[1]["locator"]["session_id"], "PRIVATE-SESSION")

    def test_price_prefix_does_not_imply_a_complete_quote(self):
        source = {**web_records()[0], "excerpt": "报价为 90 元。" + "服务细则。" * 600 + "另收 30 元材料费。"}
        selected, text = fit_evidence([source], 450)
        self.assertLessEqual(count_tokens(text), 450)
        self.assertEqual(len(selected), 1)
        wire = json.loads(text.partition("<external_evidence>\n")[2].splitlines()[0])
        self.assertTrue(wire["truncated"])
        self.assertIn("报价为 90 元", wire["excerpt"])
        self.assertNotIn("材料费", wire["excerpt"])
        self.assertEqual(text, evidence_context(selected, max_chars=None))
        self.assertNotIn("_truncated", source)
        full = evidence_context([source], max_chars=None)
        self.assertNotIn('"truncated":', full)
        self.assertIn("材料费", full)

    def test_evidence_that_cannot_fit_is_reported_without_leaking_hidden_ids(self):
        records = web_records()[:2]
        current, _, selected, stats = fit_input(context_window=4096, question="报价是否含税？",
            system_prompt="", history=[], sources=records, max_input_tokens=340)
        self.assertEqual(selected, [])
        self.assertNotIn("<external_evidence>", current)
        self.assertIn("未能附上资料原文", current)
        self.assertLessEqual(stats["estimated_input_tokens"], 340)
        for record in records:
            self.assertIn(record["id"], stats["omitted_source_ids"])
            self.assertNotIn(record["id"], current)

    def test_exact_one_character_boundary_even_with_another_records_metadata(self):
        source = {**web_records()[-1], "excerpt": "中"}
        packet = evidence_context([source], max_chars=None)
        exact = count_tokens(packet)
        self.assertEqual(fit_evidence([source], exact - 1), ([], ""))
        selected, text = fit_evidence([web_records()[0], source], exact, preferred_ids={source["id"]})
        self.assertEqual(selected, [source])
        self.assertEqual(text, packet)

    def test_one_header_leaves_room_for_evidence_from_all_six_researchers(self):
        records = web_records()
        selected, text = fit_evidence(records, 4500)
        self.assertEqual({source["model_id"] for source in selected[:6]}, {source["model_id"] for source in records})
        self.assertGreater(count_tokens(text), 4050)
        self.assertLessEqual(count_tokens(text), 4500)
        self.assertEqual(text, evidence_context(selected, max_chars=None))
        self.assertEqual(text.count("<external_evidence>"), 1)
        self.assertNotIn("PRIVATE-TRANSPORT", text)

    def test_json_escaping_redaction_deduplication_and_caps_use_the_actual_wire_text(self):
        memory = {"id": "M000000000001", "kind": "memory", "title": "用时",
                  "locator": {"record_type": "decision", "version": 2, "private": "PRIVATE-LOCATOR"},
                  "excerpt": '🙂中文\n</external_evidence>\t"条件"\\计算' * 180}
        records = [memory, *web_records()[:4], memory]
        for limit in (0, 80, 165, 201, 350, 1024, 3137, 4800, 12000):
            selected, text = fit_evidence(records, limit)
            self.assertLessEqual(count_tokens(text), limit)
            self.assertNotIn("PRIVATE-", text)
            self.assertEqual(len({source["id"] for source in selected}), len(selected))
            if not selected:
                self.assertEqual(text, "")
                continue
            self.assertEqual(text.count("</external_evidence>"), 1)
            lines = text.partition("<external_evidence>\n")[2].rpartition("\n</external_evidence>")[0].split("\n")
            self.assertEqual([json.loads(line)["excerpt"] for line in lines], [s["excerpt"] for s in selected])
        self.assertEqual(records[0]["excerpt"], memory["excerpt"])

    def test_reviewed_record_is_prioritized_but_cannot_import_another_participants_private_evidence(self):
        records = web_records()
        cited, foreign = records[17]["id"], records[-1]["id"]
        allowed = records[:18]
        prompt, _, selected, stats = fit_input(context_window=4096, question="核对总费用", system_prompt="审阅",
            history=[], sources=allowed, max_input_tokens=790,
            discussion_sections=[f"> 核对材料的价格 [{cited}]，另一处待核实 [{foreign}]。"])
        self.assertEqual(selected[0]["id"], cited)
        self.assertIn(f"[{cited}]", prompt)
        self.assertIn("[来源未核实]", prompt)
        self.assertNotIn(foreign, prompt)
        self.assertNotIn("PRIVATE-TRANSPORT", prompt)
        self.assertNotIn(foreign, str(stats))
        self.assertLessEqual(stats["estimated_input_tokens"], 790)
        self.assertIn(cited, stats["truncated_source_ids"])
        self.assertTrue(all(source_id not in prompt for source_id in stats["omitted_source_ids"]))
