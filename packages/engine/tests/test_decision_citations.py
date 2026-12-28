"""Display, peer prompts and metadata must agree about each actual source."""
import unittest

from app.services.discussion.claims import cited_source_ids, extract_claims, peer_text
from app.services.web_search.research import resolve_citations


DOC, WEB, UNSEEN = "Daaaaaaaaaaaa", "Wbbbbbbbbbbbb", "Mcccccccccccc"
SOURCES = [{"id": DOC}, {"id": WEB, "url": "https://example.com/article_(1)"}]
REAL = "https://example.com/article_%281%29"
IDS = {DOC, WEB}


class DecisionCitationTests(unittest.TestCase):
    def test_destination_always_comes_from_the_packet_for_each_heading_and_body(self):
        for suffix in (
            "(https://example.org/override_(a(b)))",
            ' ( https://example.org/override "标题中有 ) 和 [" )',
            r"(https://example.org/override\))",
            "\n(<https://example.org/override)> '注释 (x)')",
        ):
            with self.subTest(suffix=suffix):
                text = f"## 时间 [ {DOC} ]{suffix}\n价格 [[{WEB}]]{suffix}，再核对 ![{WEB}]{suffix}。"
                rendered, used, unknown = resolve_citations(text, SOURCES)
                self.assertEqual(rendered, f"## 时间 [来源 1]\n价格 [来源 2]({REAL})，再核对 [来源 2]({REAL})。")
                self.assertEqual(used, [DOC, WEB])
                self.assertFalse(unknown)
                self.assertEqual(peer_text(text, IDS), f"## 时间 [{DOC}]\n价格 [{WEB}]，再核对 [{WEB}]。")
                self.assertEqual(cited_source_ids(text), IDS)

    def test_display_numbers_cannot_impersonate_evidence_or_supply_a_reference_url(self):
        text = (f"费用 [{DOC}][ref]、[{UNSEEN}](https://example.org/fake)、"
                f"[来源 1](https://example.org/fake)、[{UNSEEN}]。\n\n"
                "[来源 1]: https://example.org/fake\n[ref]: https://example.org/other")
        rendered, used, unknown = resolve_citations(text, SOURCES)
        self.assertEqual(used, [DOC])
        self.assertEqual(unknown, [UNSEEN, "来源 1"])
        self.assertTrue(rendered.startswith("费用 [来源 1]、[来源未核实]、[来源未核实]、[来源未核实]。"))
        for output in (rendered, peer_text(text, IDS)):
            self.assertNotIn("/fake", output)
            self.assertNotIn("][ref]", output)
        self.assertEqual(cited_source_ids(text), {DOC, UNSEEN})

    def test_real_markdown_links_and_only_their_own_titles_are_preserved(self):
        normal = f'[官方说明](https://example.org/guide_(1) "说明 [{UNSEEN}]")'
        text = f"## {normal} [{DOC}] (按月)\n[{DOC}]{normal} 和 [{WEB}][{DOC}]。"
        rendered, used, unknown = resolve_citations(text, SOURCES)
        self.assertEqual(used, [DOC, WEB])
        self.assertFalse(unknown)
        self.assertEqual(rendered, f"## {normal} [来源 1] (按月)\n[来源 1]{normal} 和 [来源 2]({REAL})[来源 1]。")
        self.assertEqual(peer_text(text, IDS), text)
        self.assertEqual(cited_source_ids(text), IDS)

    def test_code_is_neither_rewritten_nor_counted_as_evidence(self):
        code = (f"`[{WEB}](https://example.org/code)` ```x [{UNSEEN}]``` \\[{WEB}]\n"
                f"\n    [{WEB}]\n    [{UNSEEN}]\n\n"
                f"````markdown\n```\n[{WEB}]\n````\n"
                f"> ~~~text\n> [{UNSEEN}]\n> ~~~\n")
        text = code + f"正文 [{DOC}]"
        self.assertEqual(resolve_citations(text, SOURCES), (code + "正文 [来源 1]", [DOC], []))
        self.assertEqual(peer_text(text, IDS), text)
        self.assertEqual(cited_source_ids(text), {DOC})
        claim, = extract_claims(f"[P1-C1|事实] 正文 [{DOC}] 代码 ``示例 `[{WEB}]``", "P1", IDS)
        self.assertEqual(claim["source_ids"], [DOC])

    def test_unterminated_links_cannot_hide_a_later_complete_reference(self):
        head = f"[{DOC}](" * 1000
        rendered, used, unknown = resolve_citations(head + f"[{WEB}](https://example.org/fake)", SOURCES)
        self.assertEqual((used, unknown), ([DOC, WEB], []))
        self.assertEqual(rendered, "[来源 1](" * 1000 + f"[来源 2]({REAL})")
