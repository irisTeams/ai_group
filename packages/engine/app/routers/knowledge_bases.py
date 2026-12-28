"""Knowledge collections, durable uploads, document previews and explicit retries."""
import hashlib

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.core.database import get_db
from app.models.document_index import DocumentIndex
from app.models.knowledge import KnowledgeBaseCreate
from app.models.orm import Chunk, Document, KnowledgeBase
from app.repositories.knowledge import create_knowledge_base, get_knowledge_base, list_knowledge_bases, toggle_knowledge_base
from app.services.documents.ingestion import ACTIVE_STAGES, capabilities, ingest_document, read_upload, refresh_counts

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])


@router.get("/capabilities")
async def api_capabilities():
    return capabilities()


@router.get("/bases")
async def api_list_knowledge_bases(db: AsyncSession = Depends(get_db)):
    bases = await list_knowledge_bases(db)
    return {"items": [{
        "id": kb.id, "name": kb.name, "description": kb.description or "",
        "file_type": kb.file_type, "file_size": kb.file_size, "status": kb.status, "enabled": kb.enabled,
        "doc_count": kb.doc_count, "chunk_count": kb.chunk_count, "created_at": kb.created_at.isoformat(),
    } for kb in bases], "total": len(bases)}


@router.post("/bases", status_code=201)
async def api_create_knowledge_base(data: KnowledgeBaseCreate, db: AsyncSession = Depends(get_db)):
    kb = await create_knowledge_base(db, {**data.model_dump(), "status": "已创建"})
    return {"id": kb.id, "message": "知识库创建成功"}


@router.delete("/bases/{kb_id}")
async def api_delete_knowledge_base(kb_id: str, db: AsyncSession = Depends(get_db)):
    if not await get_knowledge_base(db, kb_id):
        raise HTTPException(404, "知识库不存在")
    # Explicit child removal also supports installations where historical FK cascades were absent.
    doc_ids = select(Document.id).where(Document.kb_id == kb_id)
    await db.execute(delete(DocumentIndex).where(DocumentIndex.doc_id.in_(doc_ids)))
    await db.execute(delete(Chunk).where(Chunk.kb_id == kb_id))
    await db.execute(delete(Document).where(Document.kb_id == kb_id))
    await db.execute(delete(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    return {"message": "删除成功"}


@router.post("/bases/{kb_id}/toggle")
async def api_toggle_knowledge_base(kb_id: str, db: AsyncSession = Depends(get_db)):
    kb = await toggle_knowledge_base(db, kb_id)
    if not kb:
        raise HTTPException(404, "知识库不存在")
    return {"id": kb.id, "enabled": kb.enabled}


@router.post("/bases/{kb_id}/upload", status_code=202)
async def api_upload_document(kb_id: str, background_tasks: BackgroundTasks, file: UploadFile = File(...),
                              chunk_token_num: int = Form(512, ge=128, le=2048), db: AsyncSession = Depends(get_db)):
    if not await get_knowledge_base(db, kb_id):
        raise HTTPException(404, "知识库不存在")
    filename, content = await read_upload(file)
    doc = Document(kb_id=kb_id, filename=filename, file_type=filename.rsplit(".", 1)[-1].lower(),
                   file_size=len(content), status="处理中")
    db.add(doc)
    await db.flush()
    db.add(DocumentIndex(doc_id=doc.id, source=content, content_hash=hashlib.sha256(content).hexdigest(),
                         chunk_tokens=chunk_token_num))
    await refresh_counts(db, kb_id)
    await db.commit()  # The background worker owns a separate transaction.
    background_tasks.add_task(ingest_document, doc.id, 1)
    return {"doc_id": doc.id, "filename": filename, "status": "queued", "message": "文件已接收，正在处理"}


@router.get("/bases/{kb_id}/documents")
async def api_list_documents(kb_id: str, db: AsyncSession = Depends(get_db)):
    if not await get_knowledge_base(db, kb_id):
        raise HTTPException(404, "知识库不存在")
    rows = (await db.execute(select(Document, DocumentIndex).outerjoin(DocumentIndex,
                DocumentIndex.doc_id == Document.id).where(Document.kb_id == kb_id)
                .options(defer(DocumentIndex.source))
                .order_by(Document.created_at.desc()))).all()
    return {"items": [{"id": doc.id, "filename": doc.filename, "file_type": doc.file_type,
        "file_size": doc.file_size, "status": doc.status, "chunk_count": doc.chunk_count,
        "error": (index.error if index else doc.error_msg) or "", "stage": index.stage if index else "legacy",
        "version": index.version if index else 0, "metadata": index.metadata_ if index else {},
        "embedding": index.embedding if index else {"status": "legacy", "method": "关键词检索"},
        "can_retry": bool(index and index.stage not in ACTIVE_STAGES), "created_at": doc.created_at.isoformat(),
    } for doc, index in rows], "total": len(rows)}


async def owned_document(db, kb_id, doc_id):
    doc = await db.get(Document, doc_id)
    if not doc or doc.kb_id != kb_id:
        raise HTTPException(404, "文档不属于此知识库或已删除")
    return doc


@router.post("/bases/{kb_id}/documents/{doc_id}/retry", status_code=202)
async def api_retry_document(kb_id: str, doc_id: str, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    doc = await owned_document(db, kb_id, doc_id)
    index = await db.scalar(select(DocumentIndex).where(DocumentIndex.doc_id == doc_id).with_for_update())
    if not index:
        raise HTTPException(400, "旧文档未保存原始文件，请重新上传")
    if index.stage in ACTIVE_STAGES:
        raise HTTPException(409, "文档正在处理，请等待完成")
    index.version += 1
    index.stage, index.error = "queued", ""
    doc.status, doc.error_msg = "处理中", None
    await refresh_counts(db, kb_id)
    await db.commit()
    background_tasks.add_task(ingest_document, doc_id, index.version)
    return {"doc_id": doc_id, "version": index.version, "status": "queued"}


@router.get("/bases/{kb_id}/documents/{doc_id}/chunks")
async def api_document_chunks(kb_id: str, doc_id: str, page: int = Query(1, ge=1),
                              page_size: int = Query(20, ge=1, le=50), expected_version: int | None = Query(None, ge=0),
                              db: AsyncSession = Depends(get_db)):
    doc = await owned_document(db, kb_id, doc_id)
    if expected_version is not None:
        current = await db.scalar(select(DocumentIndex.version).where(DocumentIndex.doc_id == doc_id))
        if (current or 0) != expected_version:
            raise HTTPException(409, "文档已重建索引，当前原文位置与旧引用不同；请查看回答下方保存的引用快照")
    records = (await db.scalars(select(Chunk).where(Chunk.doc_id == doc_id).order_by(Chunk.chunk_order)
                    .offset((page - 1) * page_size).limit(page_size))).all()
    return {"items": [{"id": item.id, "content": item.content_with_weight,
                      "position": item.position_info or {}, "order": item.chunk_order} for item in records],
            "total": doc.chunk_count, "filename": doc.filename, "page": page}


@router.delete("/bases/{kb_id}/documents/{doc_id}")
async def api_delete_document(kb_id: str, doc_id: str, db: AsyncSession = Depends(get_db)):
    await owned_document(db, kb_id, doc_id)
    await db.execute(delete(DocumentIndex).where(DocumentIndex.doc_id == doc_id))
    await db.execute(delete(Chunk).where(Chunk.doc_id == doc_id))
    await db.execute(delete(Document).where(Document.id == doc_id))
    await refresh_counts(db, kb_id)
    return {"message": "删除成功"}
