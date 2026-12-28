"""Cold start, missing cache, Unicode and stored chunk compatibility without network."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import select
import tiktoken

from app.models.orm import Chunk
from app.services.discussion import context
from app.services.discussion.input_context import fit_input
from app.services.documents.ingestion import make_chunks
from tests import test_documents as fixtures


def reset_tokenizer():
    context._local_encoder.cache_clear()
    context._count_tokens_piece.cache_clear()


class LocalTokenizerTests(unittest.TestCase):
    def setUp(self):
        reset_tokenizer()
        self.addCleanup(reset_tokenizer)
        reads = self.enterContext(patch("tiktoken.load.read_file", side_effect=AssertionError("unexpected download")))
        self.addCleanup(reads.assert_not_called)

    def test_missing_or_damaged_cache_is_checked_once_including_parallel_cold_starts(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"TIKTOKEN_CACHE_DIR": folder}):
            target = Path(folder, context._CL100K_FILE)
            for damage in (None, b"invalid local asset"):
                with self.subTest(damage=damage):
                    reset_tokenizer()
                    if damage:
                        target.write_bytes(damage)
                    inputs = [f"第 {n} 条中文，🧪<|endoftext|>" for n in range(48)]
                    with ThreadPoolExecutor(max_workers=8) as threads:
                        counts = list(threads.map(context.count_tokens, inputs))
                    self.assertEqual(counts, [len(item.encode()) for item in inputs])
                    self.assertIsNone(context.local_encoder())
                    self.assertEqual(context._local_encoder.cache_info().misses, 1)
                    self.assertEqual(target.read_bytes() if target.exists() else None, damage)
                    _, _, _, stats = fit_input(context_window=4096, system_prompt="测试", question="继续",
                                                history=[], sources=[])
                    self.assertIn("UTF-8", stats["token_estimator"])

    def test_valid_local_encoder_matches_official_ordinary_tokens_and_chunk_boundaries(self):
        encoder = context.local_encoder()
        if encoder is None:
            self.skipTest("The official cl100k_base asset is not locally installed.")
        official = tiktoken.get_encoding("cl100k_base")
        texts = [
            "中文 English كلمات 🧪\n\nBudget: $4,150.00 / 2027-01-14\r\n",
            "She'll be here. I'D ... We've paid 3.5%.  i'm",
            "   \t \n  <|endoftext|> # <|fim_suffix|>\n code() 😅",
            "e\u0301👨‍👩‍👧‍👧\u3000\x00测试 1️⃣",
        ]
        for text in texts:
            expected = official.encode(text, disallowed_special=())
            self.assertEqual(encoder.encode_ordinary(text), expected)
            self.assertEqual(context.count_tokens(text), len(expected))
        parsed = {"sections": [(text * 30, f"page_{i}") for i, text in enumerate(texts, 1)]}
        with patch("app.services.documents.ingestion.count_uncached_tokens",
                   side_effect=lambda value: len(official.encode(value, disallowed_special=()))):
            original = make_chunks(parsed, "d", "k", 3, 128)
        self.assertGreater(len(original), 4)
        self.assertEqual(make_chunks(parsed, "d", "k", 3, 128), original)
        self.assertEqual(context._local_encoder.cache_info().misses, 1)


class OfflineIngestionTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.DocumentIntegrationTests.asyncSetUp
    asyncTearDown = fixtures.DocumentIntegrationTests.asyncTearDown
    upload = fixtures.DocumentIntegrationTests.upload
    documents = fixtures.DocumentIntegrationTests.documents
    search = fixtures.DocumentIntegrationTests.search

    async def test_empty_cache_imports_indexes_and_retrieves_without_fetching_a_tokenizer(self):
        reset_tokenizer()
        self.addCleanup(reset_tokenizer)
        text = "初步记录。" * 240 + "  comet budget 4173 yuan。 " + "交接记录。" * 180
        with patch.dict(os.environ, {"TIKTOKEN_CACHE_DIR": ""}), \
             patch("tiktoken.get_encoding", side_effect=AssertionError("must stay offline")) as loader, \
             patch("tiktoken.load.read_file", side_effect=AssertionError("unexpected download")) as reads:
            doc_id = await self.upload(text)
            self.assertEqual((await self.documents())[0]["stage"], "ready")
            result = await self.search()
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["chunks"][0]["doc_id"], doc_id)
            async with self.factory() as db:
                chunks = list(await db.scalars(select(Chunk).where(Chunk.doc_id == doc_id).order_by(Chunk.chunk_order)))
            self.assertGreater(len(chunks), 1)
            self.assertEqual("".join(item.content_with_weight for item in chunks), text)
            self.assertTrue(all(item.token_count == len(item.content_with_weight.encode()) for item in chunks))
            self.assertEqual(context._local_encoder.cache_info().misses, 1)
            loader.assert_not_called()
            reads.assert_not_called()
