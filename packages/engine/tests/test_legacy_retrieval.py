"""The older Dealer adapter must honor the same result and embedding contracts."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from app.services.retrieval.search import Dealer
from app.services.retrieval.hybrid import HybridSearch


class DealerContractTests(unittest.IsolatedAsyncioTestCase):
    def store(self, empty=False):
        fields = {"chunk": {"content_with_weight": "课程费用为 4173 元", "doc_id": "document", "docnm_kwd": "费用说明", "kb_id": "kb"}}
        return SimpleNamespace(search=Mock(return_value={}), get_total=lambda _: 0 if empty else 1,
                               get_doc_ids=lambda _: [] if empty else ["chunk"], get_fields=lambda *_: {} if empty else fields)

    async def test_ordered_keyword_and_vector_paths_preserve_retrieved_fields(self):
        for question, model in (("", None), ("课程费用", None), ("课程费用", SimpleNamespace(encode_queries=AsyncMock(return_value=[1.0, .5])))):
            with self.subTest(question=question, vector=model is not None):
                result = await Dealer(self.store()).retrieval(question, model, [], ["kb"])
                self.assertEqual(result["chunks"][0]["content_with_weight"], "课程费用为 4173 元")
                self.assertEqual(result["doc_aggs"][0]["doc_id"], "document")

    async def test_empty_results_do_not_broaden_explicit_document_scope(self):
        store = self.store(empty=True)
        await Dealer(store).search({"question": "课程费用", "doc_ids": ["selected"]}, [], ["kb"],
                                   SimpleNamespace(encode_queries=AsyncMock(return_value=[1.0, .5])))
        for call in store.search.call_args_list:
            self.assertEqual(call.args[2]["doc_id"], ["selected"])

    async def test_missing_failed_and_zero_embeddings_use_keyword_fallback(self):
        hybrid = HybridSearch()
        for model in (None, SimpleNamespace(encode_queries=AsyncMock(side_effect=RuntimeError())),
                      SimpleNamespace(encode_queries=AsyncMock(return_value=[0.0, 0.0]))):
            self.assertIsNone(await hybrid.get_vector("课程费用", model))


if __name__ == "__main__":
    unittest.main()
