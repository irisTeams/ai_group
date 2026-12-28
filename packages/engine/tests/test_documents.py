"""Real upload→parse→retrieve→model-input contracts with disposable SQLite and mock providers."""
import io
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from autogen_ext.models.replay import ReplayChatCompletionClient
from docx import Document as WordDocument
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base, get_db
from tests.pdf_fixture import make_pdf, text_at
from app.main import create_app
from app.models.document_index import DocumentIndex
from app.models.memory import Project, ProjectSession
from app.models.orm import Chunk, Document, EmbeddingConfig, KnowledgeBase, ModelConfig, ModelProvider, Session, SessionMessage
from app.models.research import EvidenceItem, ResearchRun
from app.services.documents.ingestion import make_chunks, parse_bytes, recover_document_jobs
from app.services.embedding.embedding_service import EmbeddingError, OpenAIEmbedding, validate_vectors
from app.services.parser.parsers import DocumentParseError
from app.services.projects.context import build_context_snapshot
from app.services.discussion.stream_hub import StreamHub
from app.services.sessions.titles import SessionTitleTasks


class DocumentIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        if getattr(self, "mysql", False):
            from tests.mysql_schema import isolated_mysql
            self.engine = await self.enterAsyncContext(isolated_mysql())
        else:
            self.engine = create_async_engine("sqlite+aiosqlite:///" + Path(self.tmp.name, "documents.db").as_posix())
            @event.listens_for(self.engine.sync_engine, "connect")
            def foreign_keys(connection, _):
                connection.execute("PRAGMA foreign_keys=ON")
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with self.factory() as db:
            db.add_all([KnowledgeBase(id="kb-a", name="First"), KnowledgeBase(id="kb-b", name="Other")])
            db.add(Project(id="project-a", name="Project A", knowledge_base_ids=["kb-a"]))
            db.add(ModelProvider(id="provider", name="Mock", api_base="http://127.0.0.1:1/v1"))
            await db.flush()
            db.add(ModelConfig(id="model", name="Replay", model_name="mock", provider_id="provider", api_key="fake",
                               context_window=32768))
            db.add(Session(id="session", model_ids=["model"]))
            await db.flush()
            db.add(ProjectSession(session_id="session", project_id="project-a", use_memory=False))
            await db.commit()
        self.enterContext(patch("app.core.database.AsyncSessionLocal", self.factory))
        self.enterContext(patch("app.services.sessions.titles.create_model_client",
                                side_effect=lambda model: ReplayChatCompletionClient(["资料研究"])))
        app = create_app()
        async def database():
            async with self.factory() as db:
                try:
                    yield db
                    await db.commit()
                except BaseException:
                    await db.rollback()
                    raise
        app.dependency_overrides[get_db] = database
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test")

    async def asyncTearDown(self):
        await SessionTitleTasks.shutdown()
        await self.client.aclose()
        StreamHub.remove_session("session")
        if not getattr(self, "mysql", False):
            await self.engine.dispose()
        self.tmp.cleanup()

    async def upload(self, text="Project comet budget is exactly 4173 yuan.", name="facts.txt", kb="kb-a"):
        response = await self.client.post(f"/api/knowledge/bases/{kb}/upload",
                                         files={"file": (name, text.encode() if isinstance(text, str) else text)})
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["doc_id"]

    async def documents(self):
        response = await self.client.get("/api/knowledge/bases/kb-a/documents")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["items"]

    async def search(self, **overrides):
        return await self.client.post("/api/search/", json={"kb_ids": ["kb-a"], "question": "comet budget",
                                                           "vector_similarity_weight": 0, **overrides})

    async def test_text_upload_real_search_context_citations_and_restart(self):
        doc_id = await self.upload()
        self.assertEqual((await self.documents())[0]["stage"], "ready")
        found = (await self.search()).json()
        self.assertGreater(found["total"], 0)
        self.assertEqual(found["chunks"][0]["doc_id"], doc_id)
        self.assertEqual(found["method"], "keyword")
        captured = []
        class Replay(ReplayChatCompletionClient):
            async def create_stream(self, messages, **kwargs):
                captured.append(str(messages))
                source_id = re.search(r"\bD[a-f0-9]{12}\b", str(messages))[0]
                self.chat_completions = [f"预算为 4173 元 [{source_id}]"]
                async for item in super().create_stream(messages, **kwargs):
                    yield item
        replay = Replay(["unused"])
        with patch("app.routers.single_chat.create_model_client", return_value=replay):
            response = await self.client.post("/api/chat/send", json={
                "session_id": "session", "model_id": "model", "message": "What is the comet budget?"})
        self.assertEqual(response.status_code, 202, response.text)
        self.assertTrue(captured and "exactly 4173" in captured[0])
        async with self.factory() as db:
            source = await db.scalar(select(EvidenceItem).where(EvidenceItem.kind == "document"))
            self.assertEqual(source.locator["doc_id"], doc_id)
            message = await db.scalar(select(SessionMessage).where(SessionMessage.type == "ai"))
            self.assertEqual(message.metadata_["citation_ids"], [source.id])
        # Match application shutdown order. Disposing a pool while a title job
        # owns a handle can leave that retired pool holding a SQLite file open.
        await SessionTitleTasks.shutdown()
        await self.engine.dispose()
        found_after_restart = (await self.search()).json()
        self.assertEqual(found_after_restart["chunks"][0]["chunk_id"], found["chunks"][0]["chunk_id"])
        await self.client.delete(f"/api/knowledge/bases/kb-a/documents/{doc_id}")
        async with self.factory() as db:
            snapshot = await build_context_snapshot(db, "session", "comet budget", {"model_ids": ["model"]})
            self.assertEqual(snapshot["documents"], [])
            self.assertIn({"session_id": "session", "round": 1}, snapshot["excluded_history_rounds"])
            self.assertEqual((await db.get(EvidenceItem, source.id)).excerpt, source.excerpt)

    async def test_project_scope_disable_and_delete_remove_new_context(self):
        first = await self.upload()
        await self.upload("Other comet budget is 999999 yuan.", kb="kb-b")
        response = await self.search(kb_ids=["kb-b"], project_id="project-a")
        self.assertEqual(response.status_code, 400)
        async with self.factory() as db:
            snapshot = await build_context_snapshot(db, "session", "comet budget", {"model_ids": ["model"]})
            self.assertEqual(len(snapshot["documents"]), 1)
            self.assertNotIn("999999", str(snapshot))
        await self.client.post("/api/knowledge/bases/kb-a/toggle")
        self.assertEqual((await self.search()).json()["total"], 0)
        await self.client.post("/api/knowledge/bases/kb-a/toggle")
        wrong_delete = await self.client.delete(f"/api/knowledge/bases/kb-b/documents/{first}")
        self.assertEqual(wrong_delete.status_code, 404)
        await self.client.delete(f"/api/knowledge/bases/kb-a/documents/{first}")
        self.assertEqual((await self.search()).json()["total"], 0)
        async with self.factory() as db:
            self.assertIsNone(await db.get(DocumentIndex, first))

    async def test_pdf_pages_survive_close_and_scanned_pdf_is_explicit_failure(self):
        with self.assertRaisesRegex(DocumentParseError, "PDF 无法读取"):
            parse_bytes("damaged.pdf", b"not a PDF")
        data = make_pdf([text_at("Comet budget is 4173 yuan"), text_at("Second page schedule")])
        doc_id = await self.upload(data, "plan.pdf")
        record = (await self.documents())[0]
        self.assertEqual(record["metadata"]["page_count"], 2)
        chunks = (await self.client.get(f"/api/knowledge/bases/kb-a/documents/{doc_id}/chunks")).json()["items"]
        self.assertEqual([item["position"]["page"] for item in chunks], [1, 2])
        scanned = make_pdf([""])
        scanned_id = await self.upload(scanned, "scanned.pdf")
        record = next(item for item in await self.documents() if item["id"] == scanned_id)
        self.assertEqual(record["stage"], "failed")
        self.assertIn("OCR", record["error"])
        self.assertEqual(record["chunk_count"], 0)

    async def test_docx_table_is_retrievable_with_table_locator(self):
        doc = WordDocument()
        doc.add_heading("Comet project", 1)
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text, table.cell(0, 1).text = "Budget", "Amount"
        table.cell(1, 0).text, table.cell(1, 1).text = "Comet", "4173"
        content = io.BytesIO()
        doc.save(content)
        await self.upload(content.getvalue(), "plan.docx")
        found = (await self.search()).json()["chunks"]
        self.assertEqual(found[0]["doc_type_kwd"], "table")
        self.assertIn("表格 1", found[0]["position"]["section"])
        self.assertIn("4173", found[0]["content_with_weight"])

    async def test_damaged_failure_persists_retry_and_processing_rejects_duplicate_retry(self):
        with patch("app.services.documents.ingestion.parse_bytes", side_effect=DocumentParseError("文件损坏")):
            doc_id = await self.upload()
        record = (await self.documents())[0]
        self.assertEqual((record["status"], record["error"]), ("失败", "文件损坏"))
        retried = await self.client.post(f"/api/knowledge/bases/kb-a/documents/{doc_id}/retry")
        self.assertEqual(retried.status_code, 202)
        self.assertEqual((await self.documents())[0]["version"], 2)
        self.assertEqual((await self.documents())[0]["stage"], "ready")
        stale_preview = await self.client.get(f"/api/knowledge/bases/kb-a/documents/{doc_id}/chunks?expected_version=1")
        self.assertEqual(stale_preview.status_code, 409)
        with patch("app.routers.knowledge_bases.ingest_document", new=AsyncMock()):
            await self.client.post(f"/api/knowledge/bases/kb-a/documents/{doc_id}/retry")
            duplicate = await self.client.post(f"/api/knowledge/bases/kb-a/documents/{doc_id}/retry")
            self.assertEqual(duplicate.status_code, 409)
        async with self.factory() as db:
            await recover_document_jobs(db)
        self.assertIn("重启", (await self.documents())[0]["error"])

    async def test_embedding_failure_is_keyword_only_then_rebuilds_with_matching_vectors(self):
        async with self.factory() as db:
            db.add(EmbeddingConfig(name="Mock", is_default=True, dimension=3, api_base="http://mock/v1", api_key="fake"))
            await db.commit()
        with patch("app.services.documents.ingestion.encode_texts", new=AsyncMock(return_value=[[0, 0, 0]])):
            doc_id = await self.upload()
        record = (await self.documents())[0]
        self.assertEqual(record["embedding"]["status"], "failed")
        self.assertIn("全零", record["embedding"]["error"])
        async with self.factory() as db:
            self.assertIsNone((await db.scalar(select(Chunk))).vector_768)
        self.assertGreater((await self.search()).json()["total"], 0)
        with patch("app.services.documents.ingestion.encode_texts", new=AsyncMock(return_value=[[1, 0, 0]])):
            await self.client.post(f"/api/knowledge/bases/kb-a/documents/{doc_id}/retry")
        with patch("app.services.documents.retrieval.encode_query", new=AsyncMock(return_value=[1, 0, 0])):
            found = (await self.search(question="unrelatedword", vector_similarity_weight=.3)).json()
        self.assertEqual(found["method"], "hybrid")
        self.assertEqual(found["chunks"][0]["vector_similarity"], 1)

    async def test_upload_limits_legacy_doc_and_bounded_exact_chunk_text(self):
        for name, text in (("empty.txt", b""), ("old.doc", b"legacy")):
            response = await self.client.post("/api/knowledge/bases/kb-a/upload", files={"file": (name, text)})
            self.assertEqual(response.status_code, 400)
        with patch("app.services.documents.ingestion.MAX_UPLOAD_BYTES", 16):
            response = await self.client.post("/api/knowledge/bases/kb-a/upload", files={"file": ("big.txt", b"x" * 17)})
            self.assertEqual(response.status_code, 413)
        text = "前文内容。" * 150 + "中间独有事实预算4173元。" + "后文说明。" * 150
        parsed = parse_bytes("facts.txt", text.encode())
        chunks = make_chunks(parsed, "d", "k", 1, 128)
        self.assertEqual("".join(item["content_with_weight"] for item in chunks), text)
        self.assertTrue(all(item["token_count"] <= 128 for item in chunks))
        self.assertTrue(any("预算4173" in item["content_with_weight"] for item in chunks))


class EmbeddingValidationTests(unittest.IsolatedAsyncioTestCase):
    def test_invalid_dimensions_counts_nonfinite_and_zero_vectors(self):
        for data in ([], [[1, 2]], [[0, 0, 0]], [[1, float("nan"), 0]], [[1, True, 0]]):
            with self.assertRaises(EmbeddingError):
                validate_vectors(data, 1, 3)

    async def test_http_errors_do_not_leak_body_or_credentials_and_never_make_vectors(self):
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(
            401, text="secret-token-provider-echo")))
        with patch("app.services.embedding.embedding_service.httpx.AsyncClient", return_value=client):
            with self.assertRaises(EmbeddingError) as caught:
                await OpenAIEmbedding("http://mock/v1", "secret-key", "model", 3).encode(["text"])
        self.assertIn("401", str(caught.exception))
        self.assertNotIn("secret", str(caught.exception))
