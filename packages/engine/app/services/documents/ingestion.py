"""Persistent, retryable document ingestion; never holds a DB transaction during parsing/API calls."""
import asyncio
import hashlib
import importlib.util
import re
import struct
import tempfile
import time
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update

from app.core import database
from app.models.document_index import DocumentIndex
from app.models.orm import Chunk, Document, KnowledgeBase
from app.repositories.models import get_default_embedding_config
from app.services.discussion.context import count_uncached_tokens
from app.services.embedding.embedding_service import EmbeddingError, embedding_identity, encode_texts, validate_vectors
from app.services.parser.parsers import DocumentParseError, PDFParser, get_parser

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_CHUNKS = 10000
MAX_EMBEDDING_CHUNKS = 512
EMBEDDING_BUDGET_SECONDS = 120
ACTIVE_STAGES = ("queued", "parsing", "embedding", "saving")


def capabilities():
    formats = [".txt", ".md", ".markdown", ".html", ".htm"]
    optional = []
    for module, ext, package in (("pypdfium2", ".pdf", "pypdfium2"), ("docx", ".docx", "python-docx")):
        installed = importlib.util.find_spec(module) is not None
        if installed:
            formats.append(ext)
        optional.append({"extension": ext, "available": installed, "package": package})
    return {"extensions": formats, "optional": optional, "max_bytes": MAX_UPLOAD_BYTES,
            "max_pages": 1000, "ocr": False, "legacy_doc": False}


async def read_upload(file):
    filename = (file.filename or "document.txt").replace("\\", "/").rsplit("/", 1)[-1][:400]
    extension = Path(filename).suffix.lower()
    if extension == ".doc":
        raise HTTPException(400, "暂不支持旧版 .doc，请另存为 .docx")
    if extension not in capabilities()["extensions"]:
        raise HTTPException(400, "此格式不受支持或解析依赖尚未安装，请查看支持的格式")
    content = bytearray()
    while part := await file.read(64 * 1024):
        content.extend(part)
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "文件超过 10 MB，请拆分后上传")
    if not content:
        raise HTTPException(400, "文件为空，请选择包含文字的文件")
    return filename, bytes(content)


def parse_bytes(filename, content):
    if Path(filename).suffix.lower() == ".pdf":
        return PDFParser().parse_data(content)
    # Never interpolate a supplied file name into a filesystem path.
    with tempfile.TemporaryDirectory(prefix="ai-group-document-") as directory:
        path = Path(directory, "document" + Path(filename).suffix.lower())
        path.write_bytes(content)
        return get_parser(str(path)).parse(str(path))


def make_chunks(parsed, doc_id, kb_id, version, chunk_tokens):
    chunks = []
    for section_number, (text, tag) in enumerate(parsed["sections"], 1):
        start = 0
        page = re.fullmatch(r"page_(\d+)", tag)
        while start < len(text):
            low, high = 1, min(len(text) - start, chunk_tokens * 4)
            # Most book pages fit as a single chunk. Count that exact slice
            # once rather than repeatedly tokenizing its prefixes.
            whole = count_uncached_tokens(text[start:]) if start + high == len(text) else None
            if whole is not None and whole <= chunk_tokens:
                low = high
            while low < high:
                mid = (low + high + 1) // 2
                if count_uncached_tokens(text[start:start + mid]) <= chunk_tokens:
                    low = mid
                else:
                    high = mid - 1
            end = start + low
            if end < len(text):
                boundary = max(text.rfind("\n", start + low // 2, end), text.rfind("。", start + low // 2, end))
                if boundary >= 0:
                    end = boundary + 1
            excerpt = text[start:end]
            if excerpt.strip():
                tokens = whole if whole is not None and end == len(text) else count_uncached_tokens(excerpt)
                chunks.append({"doc_id": doc_id, "kb_id": kb_id, "chunk_order": len(chunks),
                    "content_with_weight": excerpt, "token_count": tokens,
                    "doc_type_kwd": "table" if "表格" in tag else "text",
                    "position_info": {"page": int(page[1]) if page else None, "section": tag,
                                      "section_number": section_number, "offset_start": start,
                                      "offset_end": end, "index_version": version}})
            start = end
            if len(chunks) > MAX_CHUNKS:
                raise DocumentParseError("文档超过 10000 个片段，请拆分后上传")
    if not chunks:
        raise DocumentParseError("文档没有可索引的文字")
    return chunks


async def refresh_counts(db, kb_id):
    kb = await db.scalar(select(KnowledgeBase).where(KnowledgeBase.id == kb_id).with_for_update())
    if not kb:
        return
    kb.doc_count = await db.scalar(select(func.count()).select_from(Document).where(Document.kb_id == kb_id))
    kb.chunk_count = await db.scalar(select(func.count()).select_from(Chunk).join(Document).where(
        Chunk.kb_id == kb_id, Document.status == "已索引", Chunk.available_int.is_(True)))
    total_bytes = await db.scalar(select(func.sum(Document.file_size)).where(Document.kb_id == kb_id)) or 0
    kb.file_size = f"{total_bytes / 1024:.1f} KB"
    states = set((await db.scalars(select(Document.status).where(Document.kb_id == kb_id))).all())
    kb.status = "处理中" if "处理中" in states else "部分失败" if len(states) > 1 and "失败" in states else (
        "失败" if "失败" in states else "已索引" if kb.chunk_count else "已创建")
    await db.flush()


async def ingest_document(doc_id, version):
    async def stage(name, **values):
        async with database.AsyncSessionLocal() as db:
            outcome = await db.execute(update(DocumentIndex).where(DocumentIndex.doc_id == doc_id,
                DocumentIndex.version == version, DocumentIndex.stage.in_(ACTIVE_STAGES)).values(stage=name, **values))
            await db.commit()
            return outcome.rowcount == 1

    async with database.AsyncSessionLocal() as db:
        claimed = await db.execute(update(DocumentIndex).where(DocumentIndex.doc_id == doc_id,
            DocumentIndex.version == version, DocumentIndex.stage == "queued").values(stage="parsing"))
        await db.commit()
        if not claimed.rowcount:
            return
        index, doc = await db.get(DocumentIndex, doc_id), await db.get(Document, doc_id)
        if not index or not doc:
            return
        source, filename, kb_id, chunk_tokens = index.source, doc.filename, doc.kb_id, index.chunk_tokens
        config = await get_default_embedding_config(db)
        embedding_args = {key: getattr(config, key) for key in ("provider", "model_name", "api_base", "api_key", "dimension")} if config else None
        identity = embedding_identity(config) if config else {}
    try:
        parsed = await asyncio.to_thread(parse_bytes, filename, source)
        chunks = await asyncio.to_thread(make_chunks, parsed, doc_id, kb_id, version, chunk_tokens)
        meta = {**parsed.get("metadata", {}), "page_count": parsed.get("page_count"),
                "parser_version": 1, "chunk_count": len(chunks)}
        embedding = {"status": "not_configured", "method": "关键词检索"}
        if embedding_args and embedding_args["provider"] != "dummy":
            if not await stage("embedding", metadata_=meta):
                return
            try:
                if len(chunks) > MAX_EMBEDDING_CHUNKS:
                    raise EmbeddingError("超过自动向量索引的 512 片段上限，请拆分文件；原文已保留用于关键词检索")
                deadline = time.monotonic() + EMBEDDING_BUDGET_SECONDS
                vectors = []
                for start in range(0, len(chunks), 16):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise EmbeddingError("向量索引超过 120 秒预算；本次保留关键词索引")
                    if not await stage("embedding", metadata_={**meta, "embedded_chunks": start}):
                        return
                    batch = chunks[start:start + 16]
                    encoded = await asyncio.wait_for(encode_texts([item["content_with_weight"] for item in batch],
                                                                 **embedding_args), timeout=min(50, remaining))
                    vectors.extend(validate_vectors(encoded, len(batch), embedding_args["dimension"]))
                for item, vector in zip(chunks, vectors):
                    item["vector_768"] = struct.pack(f"<{len(vector)}f", *vector)
                embedding = {**identity, "status": "ready", "method": "关键词与向量混合检索"}
            except (EmbeddingError, TimeoutError, OverflowError, struct.error) as exc:
                for item in chunks:
                    item.pop("vector_768", None)
                embedding = {**identity, "status": "failed", "method": "关键词检索",
                             "error": str(exc) if isinstance(exc, EmbeddingError) else "向量索引失败，可重试"}
        if not await stage("saving", metadata_=meta, embedding=embedding):
            return
        async with database.AsyncSessionLocal() as db:
            index = await db.scalar(select(DocumentIndex).where(DocumentIndex.doc_id == doc_id).with_for_update())
            doc = await db.get(Document, doc_id)
            if not index or not doc or index.version != version or index.stage != "saving":
                return
            await db.execute(delete(Chunk).where(Chunk.doc_id == doc_id))
            db.add_all([Chunk(**item) for item in chunks])
            index.stage, index.error = "ready", ""
            doc.status, doc.chunk_count, doc.error_msg = "已索引", len(chunks), None
            await db.flush()
            await refresh_counts(db, kb_id)
            await db.commit()
    except Exception as exc:
        error = str(exc) if isinstance(exc, DocumentParseError) else "文档处理失败，请检查文件或重试"
        async with database.AsyncSessionLocal() as db:
            outcome = await db.execute(update(DocumentIndex).where(DocumentIndex.doc_id == doc_id,
                DocumentIndex.version == version, DocumentIndex.stage.in_(ACTIVE_STAGES)).values(stage="failed", error=error))
            if outcome.rowcount:
                await db.execute(update(Document).where(Document.id == doc_id).values(status="失败", error_msg=error))
                await refresh_counts(db, kb_id)
            await db.commit()


async def recover_document_jobs(db):
    jobs = list((await db.scalars(select(DocumentIndex).where(DocumentIndex.stage.in_(ACTIVE_STAGES)))).all())
    for job in jobs:
        job.stage, job.error = "failed", "服务重启，处理已中断；请点击重试"
        await db.execute(update(Document).where(Document.id == job.doc_id).values(status="失败", error_msg=job.error))
    await db.flush()
    kb_ids = set((await db.scalars(select(Document.kb_id).where(Document.id.in_([job.doc_id for job in jobs])))).all())
    for kb_id in kb_ids:
        await refresh_counts(db, kb_id)
    await db.commit()
