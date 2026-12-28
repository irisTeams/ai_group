"""Semantic retrieval, reranking and batch setup use disposable SQLite and mock HTTP only."""
import asyncio
import re
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from autogen_core import CancellationToken
from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy import delete, select

from tests import test_documents as fixtures
from app.models.orm import EmbeddingConfig, RerankConfig, ModelConfig, ModelProvider, Session, KnowledgeBase
from app.models.research import ResearchRun, EvidenceItem
from app.models.document_index import DocumentIndex
from app.services.discussion.runs import claim_run, begin_run
from app.services.projects.documents import prepare_run_documents
from app.services.reranking.remote import RerankError, rerank_documents
from app.repositories.models import create_model_config


class KnowledgePipelineTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.DocumentIntegrationTests.asyncSetUp
    asyncTearDown = fixtures.DocumentIntegrationTests.asyncTearDown
    upload = fixtures.DocumentIntegrationTests.upload
    search = fixtures.DocumentIntegrationTests.search

    async def semantic_index(self):
        async with self.factory() as db:
            db.add(EmbeddingConfig(name="Mock vector", is_default=True, dimension=3, api_base="http://mock/v1", api_key="fake"))
            db.add(RerankConfig(name="Mock rank", provider="openai", model_name="rank", is_default=True, api_base="http://mock/v1", api_key="fake"))
            await db.commit()
        with patch("app.services.documents.ingestion.encode_texts", AsyncMock(return_value=[[1, 0, 0]])):
            await self.upload("The annual ceiling is 4173 yuan.")

    async def test_semantic_evidence_reaches_single_and_every_discussion_model(self):
        await self.semantic_index()
        captured = []
        class Capture(ReplayChatCompletionClient):
            def __init__(self):
                super().__init__(["placeholder"] * 20)
            async def create_stream(self, messages, **kwargs):
                text = str(messages)
                captured.append(text)
                citation = re.search(r"\bD[a-f0-9]{12}\b", text)
                self.chat_completions[self._current_index] = "4173 yuan." + (f"[{citation[0]}]" if citation else "")
                async for item in super().create_stream(messages, **kwargs):
                    yield item
        encoder, ranker = AsyncMock(return_value=[1, 0, 0]), AsyncMock(return_value={0: .95})
        with patch("app.services.documents.retrieval.encode_query", encoder), patch("app.services.documents.retrieval.rerank_documents", ranker):
            with patch("app.routers.single_chat.create_model_client", return_value=Capture()):
                sent = await self.client.post("/api/chat/send", json={"session_id": "session", "model_id": "model", "message": "How much money may I spend?"})
            self.assertEqual(sent.status_code, 202, sent.text)
            self.assertTrue(captured and "annual ceiling is 4173" in captured[0])
            async with self.factory() as db:
                db.add(ModelConfig(id="model-b", name="Second", model_name="mock", provider_id="provider", api_key="fake", context_window=32768))
                session = await db.get(Session, "session")
                session.model_ids = ["model", "model-b"]
                session.chief_judge_id = "model"
                await db.commit()
            captured.clear()
            with patch("app.services.discussion.debate_service.create_model_client", side_effect=lambda _: Capture()):
                sent = await self.client.post("/api/discussion/start", json={"session_id": "session", "model_ids": ["model", "model-b"],
                    "question": "How much money may I spend?", "web_search": False, "max_response_models": 0})
            self.assertEqual(sent.status_code, 202, sent.text)
            self.assertGreaterEqual(len(captured), 5)
            self.assertTrue(all("annual ceiling is 4173" in text for text in captured))
            # One shared retrieval per run, not one call per participant or stage.
            self.assertEqual(encoder.await_count, 2)
            self.assertEqual(ranker.await_count, 2)
        async with self.factory() as db:
            runs = list((await db.scalars(select(ResearchRun))).all())
            self.assertTrue(all(run.context_snapshot["document_retrieval"]["rerank"]["status"] == "applied" for run in runs))

    async def test_rerank_changes_order_and_failure_preserves_original(self):
        first = await self.upload("comet budget budget", name="first.txt")
        second = await self.upload("comet budget planning", name="second.txt")
        original = (await self.search()).json()
        async with self.factory() as db:
            db.add(RerankConfig(name="Mock", provider="openai", model_name="rank", api_base="http://mock/v1", api_key="fake"))
            await db.commit()
        with patch("app.services.documents.retrieval.rerank_documents", AsyncMock(return_value={0: .1, 1: .9})):
            ranked = (await self.search()).json()
        self.assertEqual(ranked["chunks"][0]["doc_id"], original["chunks"][1]["doc_id"])
        self.assertEqual(ranked["rerank"]["status"], "applied")
        with patch("app.services.documents.retrieval.rerank_documents", AsyncMock(side_effect=RerankError("unavailable"))):
            fallback = (await self.search()).json()
        self.assertEqual([hit["doc_id"] for hit in fallback["chunks"]], [hit["doc_id"] for hit in original["chunks"]])
        self.assertEqual(fallback["rerank"]["status"], "failed")
        self.assertTrue(fallback["warnings"])

    async def test_no_transaction_during_network_and_disabled_sources_not_saved(self):
        await self.semantic_index()
        async with self.factory() as db:
            _, run = await claim_run(db, "session", "How much money?", "single", {"model_ids": ["model"]})
            await db.commit()
            run = await begin_run(db, run.id)
            async def encode(*args, **kwargs):
                self.assertFalse(db.in_transaction())
                async with self.factory() as changed:
                    (await changed.get(KnowledgeBase, "kb-a")).enabled = False
                    await changed.commit()
                return [1, 0, 0]
            with patch("app.services.documents.retrieval.encode_query", side_effect=encode), patch("app.services.documents.retrieval.rerank_documents", AsyncMock(return_value={0: .9})):
                await prepare_run_documents(db, run, CancellationToken())
            self.assertEqual(run.context_snapshot["documents"], [])
            self.assertIsNone(await db.scalar(select(EvidenceItem).where(EvidenceItem.kind == "document")))

    async def test_cancellation_stops_retrieval_before_rerank_and_model(self):
        await self.semantic_index()
        async with self.factory() as db:
            _, run = await claim_run(db, "session", "How much money?", "single", {"model_ids": ["model"]})
            await db.commit()
            run = await begin_run(db, run.id)
            token = CancellationToken()
            async def encode(*args, **kwargs):
                token.cancel()
                await asyncio.sleep(0)
                return [1, 0, 0]
            ranker = AsyncMock()
            with patch("app.services.documents.retrieval.encode_query", side_effect=encode), patch("app.services.documents.retrieval.rerank_documents", ranker):
                with self.assertRaises(asyncio.CancelledError):
                    await prepare_run_documents(db, run, token)
            ranker.assert_not_awaited()

    async def test_legacy_keyword_chunks_without_index_metadata_remain_available(self):
        doc_id = await self.upload()
        async with self.factory() as db:
            await db.execute(delete(DocumentIndex).where(DocumentIndex.doc_id == doc_id))
            await db.commit()
            _, run = await claim_run(db, "session", "comet budget", "single", {"model_ids": ["model"]})
            await db.commit()
            run = await begin_run(db, run.id)
            await prepare_run_documents(db, run, CancellationToken())
            self.assertEqual(run.context_snapshot["documents"][0]["index_version"], 0)
            self.assertIn("4173", (await db.scalar(select(EvidenceItem).where(EvidenceItem.kind == "document"))).excerpt)

    async def test_batch_add_is_atomic_and_retry_skips_existing(self):
        body = {"provider_name": "Batch", "api_base": "http://mock/v1", "api_key": "private-test-value", "models": [
            {"name": "A", "model_name": "model-a", "context_window": 65536, "accepts_image": True},
            {"name": "B", "model_name": "model-b"}]}
        result = await self.client.post("/api/models/connections/batch", json=body)
        self.assertEqual(result.status_code, 201, result.text)
        self.assertEqual(len(result.json()["ids"]), 2)
        retry = await self.client.post("/api/models/connections/batch", json=body)
        self.assertEqual(retry.json()["ids"], [])
        self.assertEqual(len(retry.json()["skipped_ids"]), 2)
        async with self.factory() as db:
            model = await db.get(ModelConfig, result.json()["ids"][0])
            self.assertEqual(model.context_window, 65536)
            self.assertTrue(model.accepts_image)
        invalid = await self.client.post("/api/models/connections/batch", json={**body, "provider_name": "Invalid", "models": [body["models"][0], {"name": "bad", "model_name": " "}]})
        self.assertEqual(invalid.status_code, 422)
        async with self.factory() as db:
            self.assertIsNone(await db.scalar(select(ModelProvider).where(ModelProvider.name == "Invalid")))
        self.assertNotIn("private-test-value", result.text)

    async def test_custom_config_rejects_unsupported_provider_and_preserves_secret(self):
        body = {"name": "Vector", "provider": "openai", "model_name": "embedding", "api_base": "http://mock/v1", "api_key": "private-test-value", "dimension": 3}
        bad = await self.client.post("/api/embedding/configs", json={**body, "provider": "huggingface"})
        self.assertEqual(bad.status_code, 400)
        created = await self.client.post("/api/embedding/configs", json=body)
        self.assertEqual(created.status_code, 201, created.text)
        cid = created.json()["id"]
        changed = await self.client.put(f"/api/embedding/configs/{cid}", json={"name": "Renamed", "api_key": ""})
        self.assertEqual(changed.status_code, 200)
        rejected = await self.client.put(f"/api/embedding/configs/{cid}", json={"api_base": "http://other/v1", "api_key": ""})
        self.assertEqual(rejected.status_code, 400)
        async with self.factory() as db:
            self.assertEqual((await db.get(EmbeddingConfig, cid)).api_key, "private-test-value")
        listing = await self.client.get("/api/embedding/configs")
        self.assertNotIn("private-test-value", listing.text)

    async def test_batch_failure_rolls_back_and_inherited_endpoint_is_deduplicated(self):
        body = {"provider_name": "Rollback", "api_base": "http://mock/v1", "api_key": "fixture-only", "models": [
            {"name": "A", "model_name": "new-a"}, {"name": "B", "model_name": "new-b"}]}
        from fastapi import HTTPException
        calls = 0
        async def fail_second(db, values):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise HTTPException(503, "Simulated persistence failure")
            return await create_model_config(db, values)
        with patch("app.services.models.connections.create_model_config", side_effect=fail_second):
            failed = await self.client.post("/api/models/connections/batch", json=body)
        self.assertEqual(failed.status_code, 503)
        async with self.factory() as db:
            self.assertIsNone(await db.scalar(select(ModelConfig).where(ModelConfig.model_name == "new-a")))
            self.assertIsNone(await db.scalar(select(ModelProvider).where(ModelProvider.name == "Rollback")))
        retry = await self.client.post("/api/models/connections/batch", json={**body,
            "api_base": "http://127.0.0.1:1/v1", "models": [{"name": "Existing", "model_name": "mock"}]})
        self.assertEqual(retry.json(), {"ids": [], "skipped_ids": ["model"]})


class RerankResponseTests(unittest.IsolatedAsyncioTestCase):
    async def test_valid_response_indices_and_malformed_or_redirect_rejection(self):
        for response, valid in [(httpx.Response(200, json={"results": [{"index": 1, "relevance_score": .9}, {"index": 0, "relevance_score": .1}]}), True),
                                (httpx.Response(200, json={"results": [{"index": 0, "relevance_score": .5}] * 2}), False),
                                (httpx.Response(302, headers={"Location": "https://other/"}), False),
                                (httpx.Response(401, text="secret-test-value"), False)]:
            requests = []
            def handle(request):
                requests.append(request)
                return response
            client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
            with patch("app.services.reranking.remote.httpx.AsyncClient", return_value=client):
                call = rerank_documents("question", ["first", "second"], provider="openai", model_name="rank", api_base="https://mock/v1", api_key="secret-test-value")
                if valid:
                    self.assertEqual(await call, {1: .9, 0: .1})
                else:
                    with self.assertRaises(RerankError) as caught:
                        await call
                    self.assertNotIn("secret-test-value", str(caught.exception))
            self.assertEqual(len(requests), 1)
