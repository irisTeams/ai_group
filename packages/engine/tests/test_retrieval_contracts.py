"""分词兼容性、文档命中与可选评分的离线契约。"""
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

import numpy as np

from app.core.tokenizer import RAGTokenizer
from app.models.knowledge import KnowledgeBaseCreate
from app.repositories.document_store import DocStoreConnection
from app.services.augmentation.enhancers import retrieval_by_children
from app.services.augmentation.kg_search import KGSearch
from app.services.augmentation.prompt import insert_citations, kb_prompt
from app.services.chunking.utils import num_tokens_from_string
from app.services.retrieval.hybrid import HybridSearch
from app.services.retrieval.queryer import FulltextQueryer
from app.services.retrieval.search import Dealer
from app.services.retrieval.utils import strQ2B, tradi2simp


class QueryTextTests(TestCase):
    def test_collection_name_is_not_blank_and_type_matches_storage_size(self):
        self.assertEqual(KnowledgeBaseCreate(name=" 课程资料 ").name, "课程资料")
        with self.assertRaises(ValueError):
            KnowledgeBaseCreate(name="  ")
        with self.assertRaises(ValueError):
            KnowledgeBaseCreate(name="课程资料", file_type="x" * 21)

    def test_index_terms_and_subword_caps(self):
        tokenizer = RAGTokenizer()
        self.assertEqual(tokenizer.tokenize("中文 Running quickly"), "中__n 文__n Running__v quickly__a")
        self.assertEqual(tokenizer.fine_grained_tokenize("abcde__n 日__n"), "ab abc bc bcd cd 日")
        self.assertEqual(len(tokenizer.fine_grained_tokenize("abcde__n " * 900).split()), 100)
        self.assertEqual(tokenizer.freq("the and 课程 课"), {"课": 2, "程": 1})
        self.assertEqual(tokenizer.freq("cost__2026 cost__2027"), {"cost__2026": 1, "cost__2027": 1})

    def test_mixed_script_normalization_preserves_raw_source(self):
        original = "ＡＩ與資料　Ｂ？①"
        self.assertEqual(strQ2B(original), "AI與資料 B?①")
        self.assertEqual(tradi2simp("會議資料與時間"), "会议资料与时间")
        query, keywords = FulltextQueryer().question(original)
        self.assertIn("ai 与资料", query.extra_options["original_query"])
        self.assertIn("ai", keywords)
        self.assertEqual(original, "ＡＩ與資料　Ｂ？①")

    def test_zero_vectors_do_not_emit_warnings_or_reduce_keyword_scores(self):
        search = HybridSearch()
        with np.errstate(all="raise"):
            scores, terms, vectors = search.hybrid_similarity([0, 0], [[0, 0], [1, 2]], ["费用"], [["费用"], ["日期"]])
        np.testing.assert_array_equal(scores, terms)
        np.testing.assert_array_equal(vectors, [0, 0])
        self.assertGreater(terms[0], terms[1])

    def test_missing_scores_remain_missing_after_parent_merge(self):
        chunks = [{"mom_id": "a", "content_ltks": "单价"},
                  {"mom_id": "b", "content_ltks": "教材", "similarity": 0.7},
                  {"mom_id": "b", "content_ltks": "评测", "similarity": None}]
        result = retrieval_by_children(chunks)
        self.assertEqual(result[0]["similarity"], 0.7)
        self.assertEqual(result[0]["content_with_weight"], "教材\n评测")
        self.assertNotIn("similarity", result[1])
        self.assertNotIn("similarity", chunks[0])

    def test_zero_vector_in_one_document_does_not_dilute_its_keyword_score(self):
        with np.errstate(all="raise"):
            scores, terms, vectors = HybridSearch().hybrid_similarity(
                [1, 0], [[0, 0], [0, 1], [1, 0]], ["预算"], [["预算"]] * 3,
            )
        np.testing.assert_array_equal(vectors, [0, 0, 1])
        np.testing.assert_allclose(scores, [terms[0], terms[1] * 0.3, terms[2] * 0.3 + 0.7])

    def test_shared_parent_number_does_not_merge_separate_documents(self):
        rows = [{"kb_id": "kb", "doc_id": doc, "mom_id": "1", "content_with_weight": text}
                for doc, text in [("a", "甲"), ("b", "乙"), ("a", "丙")]]
        merged = retrieval_by_children(rows)
        self.assertEqual({row["doc_id"]: row["content_with_weight"] for row in merged},
                         {"a": "甲\n丙", "b": "乙"})

    def test_long_document_prompts_and_short_answers_keep_boundaries(self):
        chunks = [{"content_with_weight": "课程费用清单", "docnm_kwd": "预算"}] * 4
        maximum = num_tokens_from_string("## 预算\n### 1. 课程费用清单")
        self.assertEqual(kb_prompt({"chunks": chunks}, max_tokens=maximum), ["## 预算\n### 1. 课程费用清单"])
        answer = "好。\n课程费用清单。\n```text\n课程费用清单。\n```\n完。"
        cited, indices = insert_citations(answer, chunks)
        self.assertEqual(indices, {0, 1, 2})
        self.assertEqual(cited, answer.replace("清单。", "清单。[ID:0,1,2]", 1))


def store_for(records, scores=None):
    store = SimpleNamespace(
        search=Mock(return_value={}),
        get_total=lambda _: len(records),
        get_doc_ids=lambda _: list(records),
        get_fields=lambda *_: records,
    )
    if scores is not None:
        store.get_scores = lambda _: scores
    return store


class OptionalRetrievalScores(IsolatedAsyncioTestCase):
    async def test_order_only_index_needs_no_artificial_score_or_unrelated_fields(self):
        class TextIndex(DocStoreConnection):
            def search(self, *args):
                return {"match": {"content_with_weight": "费用"}, "unrelated": {"content_with_weight": "无关"}}

            def get_total(self, result):
                return 1

            def get_doc_ids(self, result):
                return ["match"]

            def get_fields(self, result, fields):
                return result

        hit = await Dealer(TextIndex()).search({"question": "费用"}, [], ["kb"])
        self.assertEqual(hit.fields_map, {"match": {"content_with_weight": "费用"}})

    async def test_explicit_empty_scope_avoids_the_store_and_embedding(self):
        store = store_for({"secret": {"content_with_weight": "无权读取"}})
        encoder = SimpleNamespace(encode_queries=AsyncMock())
        for bases, docs in [([], None), (["kb"], [])]:
            result = await Dealer(store).retrieval("费用", encoder, [], bases, doc_ids=docs)
            self.assertEqual(result, {"total": 0, "chunks": [], "doc_aggs": []})
        store.search.assert_not_called()
        encoder.encode_queries.assert_not_awaited()

    async def test_unavailable_foreign_and_missing_records_are_not_passed_to_reranking(self):
        rows = {
            "ok": {"kb_id": "kb", "doc_id": "a", "content_with_weight": "甲"},
            "wrong": {"kb_id": "kb", "doc_id": "b", "content_with_weight": "乙"},
            "foreign": {"kb_id": "other", "doc_id": "a", "content_with_weight": "丙"},
            "disabled": {"kb_id": "kb", "doc_id": "a", "content_with_weight": "丁", "available_int": 0},
            "missing": {},
        }
        reranker = SimpleNamespace(similarity=Mock())
        result = await Dealer(store_for(rows)).retrieval(
            "费用", None, [], ["kb"], doc_ids=["a"], rerank_mdl=reranker,
        )
        self.assertEqual(result["total"], 1)
        self.assertEqual([row["chunk_id"] for row in result["chunks"]], ["ok"])
        reranker.similarity.assert_not_called()

    async def test_vector_weight_controls_embedding_and_search_fusion(self):
        store = store_for({"a": {"content_with_weight": "费用"}})
        encoder = SimpleNamespace(encode_queries=AsyncMock(return_value=[0.5, 0.8]))
        dealer = Dealer(store)
        await dealer.retrieval("费用", encoder, ["workspace"], ["kb"], vector_similarity_weight=0)
        encoder.encode_queries.assert_not_awaited()
        self.assertEqual(len(store.search.call_args.args[3]), 1)
        await dealer.retrieval("费用", encoder, ["workspace"], ["kb"], vector_similarity_weight=0.75)
        encoder.encode_queries.assert_awaited_once()
        self.assertEqual(store.search.call_args.args[3][-1].fusion_params["weights"], "0.25,0.75")
        self.assertEqual(store.search.call_args.args[7], ["workspace"])

    async def test_graph_reports_only_actual_scores_and_observes_limits(self):
        store = store_for(
            {"first": {"entity_kwd": "预算", "rank_flt": 3},
             "second": {"entity_kwd": "课程", "rank_flt": 1},
             "last": {"entity_kwd": "低相关"}},
            {"first": 0.68, "second": 0.81, "last": 0.1},
        )
        graph = KGSearch(store)
        result = await graph.retrieval("预算", [], ["kb"], rel_topn=0, ent_topn=1)
        self.assertIn("预算 (sim=0.680)", result["content_with_weight"])
        self.assertNotIn("低相关", result["content_with_weight"])
        self.assertEqual(result["similarity"], 0.68)
        self.assertNotIn("vector_similarity", result)
        self.assertEqual(await graph.retrieval("预算", [], ["kb"], max_token=1), {})
        self.assertEqual(store.search.call_args.args[2]["kb_id"], ["kb"])

    async def test_graph_without_backend_scores_keeps_evidence_but_does_not_assign_confidence(self):
        rows = {"a": {"from_entity_kwd": "课程", "to_entity_kwd": "教材", "weight_int": 9}}
        for scores in (None, {}, {"a": float("nan")}, {"a": "invalid"}):
            with self.subTest(scores=scores):
                graph = KGSearch(store_for(rows, scores))
                result = await graph.retrieval("课程", [], ["kb"], ent_topn=0)
                self.assertIn("课程 -> 教材", result["content_with_weight"])
                self.assertNotIn("sim=", result["content_with_weight"])
                self.assertNotIn("similarity", result)
                self.assertNotIn("vector_similarity", result)
        self.assertEqual(await KGSearch().retrieval("课程", [], ["kb"]), {})

    async def test_unscored_documents_survive_missing_and_partial_reranker_responses(self):
        store = store_for({"a": {"content_ltks": "课程"}, "b": {"content_ltks": "教材"}}, {"b": 0.4})
        for scorer in [None, Mock(return_value=([0.5], None)), Mock(side_effect=ValueError("PRIVATE_MESSAGE"))]:
            ranker = SimpleNamespace(similarity=scorer) if scorer else None
            with patch("builtins.print") as log:
                result = await Dealer(store).retrieval("书", None, [], ["kb"], rerank_mdl=ranker)
            log.assert_not_called()
            self.assertEqual([chunk["chunk_id"] for chunk in result["chunks"]], ["a", "b"])
            self.assertNotIn("similarity", result["chunks"][0])
            self.assertEqual(result["chunks"][1]["similarity"], 0.4)

    async def test_async_reranker_keeps_distinct_score_types_and_page_offsets(self):
        rows = {str(i): {"content_ltks": str(i), "vector_similarity": 0.15} for i in range(4)}
        reranker = SimpleNamespace(similarity=AsyncMock(return_value=(np.array([0.4, 0.8, 0.9, 0.6]), 1)))
        result = await Dealer(store_for(rows)).retrieval(
            "书", None, [], ["kb"], page_size=2, page=2, rerank_mdl=reranker,
        )
        self.assertEqual([chunk["chunk_id"] for chunk in result["chunks"]], ["3", "0"])
        self.assertEqual(result["chunks"][0]["similarity"], 0.6)
        self.assertEqual(result["chunks"][0]["vector_similarity"], 0.15)

    async def test_relaxed_search_reuses_embedding_and_preserves_document_scope(self):
        store = store_for({})
        encoder = SimpleNamespace(encode_queries=AsyncMock(return_value=[0.2, 0.8]))
        await Dealer(store).search({"question": "费用", "doc_ids": ["item"]}, [], ["kb"], encoder)
        self.assertEqual(store.search.call_count, 2)
        self.assertEqual(encoder.encode_queries.await_count, 1)
        self.assertEqual([call.args[2]["doc_id"] for call in store.search.call_args_list], [["item"], ["item"]])
        thresholds = [call.args[3][1].extra_options["similarity"] for call in store.search.call_args_list]
        self.assertEqual(thresholds, [0.2, 0.17])
