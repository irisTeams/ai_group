"""Explicitly scoped lexical retrieval with optional validated vector fusion."""
import asyncio
import numpy as np
from collections import Counter

from fastapi import HTTPException
from sqlalchemy import case, literal, or_, select

from app.models.document_index import DocumentIndex
from app.models.memory import Project
from app.models.orm import Chunk, Document, KnowledgeBase
from app.repositories.models import get_default_embedding_config, get_default_rerank_config
from app.services.reranking.remote import RerankError, rerank_documents
from app.services.embedding.embedding_service import EmbeddingError, embedding_identity, encode_query, validate_vectors
from app.services.documents.text_search import candidate_terms, rank_texts

MAX_CANDIDATES = 5000


def vector_matches(rows, query, threshold):
    """Score bounded batches of little-endian float32 blobs without Python float lists."""
    target = np.asarray(query, dtype=np.float64)
    target /= np.linalg.norm(target)
    scores = {}
    for start in range(0, len(rows), 128):
        batch = rows[start:start + 128]
        indices = [i for i, blob in batch if blob and len(blob) == target.size * 4]
        if not indices:
            continue
        blobs = b"".join(blob for _, blob in batch if blob and len(blob) == target.size * 4)
        vectors = np.frombuffer(blobs, dtype="<f4").reshape(len(indices), -1)
        # Promote before squaring so a finite float32 cannot overflow the norm.
        with np.errstate(invalid="ignore", divide="ignore"):
            norms = np.sqrt(np.einsum("ij,ij->i", vectors, vectors, dtype=np.float64))
            cosine = np.einsum("ij,j->i", vectors, target) / norms
        for i, value in zip(indices, cosine):
            if np.isfinite(value) and value >= threshold:
                scores[i] = min(1.0, float(value))
    return scores


async def load_retrieval_inputs(db, question, kb_ids, *, project_id=None, doc_ids=None,
                                vector_weight=0.3, allow_embedding=True, allow_rerank=True):
    """Database-only snapshot. Callers can release transactions before external requests."""
    kb_ids = list(dict.fromkeys(kb_ids))
    if project_id:
        project = await db.get(Project, project_id)
        if not project or project.archived:
            raise HTTPException(404, "项目不存在或已归档")
        if not set(kb_ids).issubset(project.knowledge_base_ids or []):
            raise HTTPException(400, "所选资料不在此项目的知识库范围内")
    response = {"total": 0, "chunks": [], "doc_aggs": [], "keywords": candidate_terms(question),
                "method": "keyword", "warnings": [], "candidate_limit": MAX_CANDIDATES, "truncated": False,
                "rerank": {"status": "disabled", "model": None, "candidates": 0}}
    inputs = {"question": question, "response": response, "rows": [], "embedding": None, "rerank": None}
    if not kb_ids or not question.strip():
        return inputs
    active = set((await db.scalars(select(KnowledgeBase.id).where(KnowledgeBase.id.in_(kb_ids),
                                                                KnowledgeBase.enabled.is_(True)))).all())
    if active != set(kb_ids):
        response["warnings"].append("已跳过停用或删除的知识库")
    if not active:
        return inputs
    config = await get_default_embedding_config(db) if allow_embedding and vector_weight > 0 else None
    if config and config.provider != "dummy":
        inputs["embedding"] = {key: getattr(config, key) for key in
                               ("provider", "model_name", "api_base", "api_key", "dimension")}
        inputs["identity"] = embedding_identity(config)
    rerank = await get_default_rerank_config(db) if allow_rerank else None
    if rerank:
        inputs["rerank"] = {key: getattr(rerank, key) for key in ("provider", "model_name", "api_base", "api_key")}
    # Project only what scoring and the evidence snapshot actually consume.
    vector = Chunk.vector_768 if inputs["embedding"] else literal(None)
    statement = (select(Chunk.id, Chunk.doc_id, Chunk.kb_id, Chunk.content_with_weight,
                        Chunk.doc_type_kwd, Chunk.position_info, Chunk.chunk_order, Document.filename,
                        DocumentIndex.version, DocumentIndex.embedding, vector.label("vector"))
        .join(Document, Chunk.doc_id == Document.id)
        .outerjoin(DocumentIndex, DocumentIndex.doc_id == Document.id)
        .where(Chunk.kb_id.in_(active), Chunk.available_int.is_(True), Document.status == "已索引"))
    if doc_ids is not None:
        statement = statement.where(Chunk.doc_id.in_(doc_ids))
    if response["keywords"]:
        keyword_match = or_(*[Chunk.content_with_weight.contains(term, autoescape=True)
                              for term in response["keywords"]])
        if inputs["embedding"]:
            # Older literal matches should not disappear behind 5000 newer, unrelated chunks.
            statement = statement.order_by(case((keyword_match, 0), else_=1))
        else:
            statement = statement.where(keyword_match)
    elif not inputs["embedding"]:
        return inputs
    rows = (await db.execute(statement.order_by(Chunk.created_at.desc(), Chunk.id).limit(MAX_CANDIDATES + 1))).all()
    response["truncated"] = len(rows) > MAX_CANDIDATES
    rows = rows[:MAX_CANDIDATES]
    if response["truncated"]:
        response["warnings"].append("匹配资料较多，仅检索 5000 个候选片段（优先关键词命中）；请缩小知识库或查询范围")
    inputs["rows"] = rows
    return inputs


async def _rank_vectors(inputs, question, similarity_threshold):
    response, rows = inputs["response"], inputs["rows"]
    config = inputs["embedding"]
    vector_scores = {}
    if config:
        fingerprint = inputs["identity"]["fingerprint"]
        vectors = [(index, row.vector) for index, row in enumerate(rows)
                   if row.embedding and row.embedding.get("status") == "ready"
                   and row.embedding.get("fingerprint") == fingerprint
                   and row.vector and len(row.vector) == config["dimension"] * 4]
        if len(vectors) != len(rows):
            response["warnings"].append("部分文档的向量索引未就绪或配置已变化，仍参与关键词检索；可重建索引")
        if vectors:
            try:
                query_vector = await asyncio.wait_for(encode_query(question, **config), timeout=25)
                validate_vectors([query_vector], 1, config["dimension"])
            except (EmbeddingError, TimeoutError):
                response["warnings"].append("向量查询失败，本次使用关键词检索")
            else:
                vector_scores = await asyncio.to_thread(vector_matches, vectors, query_vector, similarity_threshold)
                if vector_scores:
                    response["method"] = "hybrid"
    return vector_scores


async def rank_retrieval_inputs(inputs, *, limit=8, offset=0, vector_weight=0.3,
                                similarity_threshold=0.2, distinct_excerpts=False):
    question, response, rows = inputs["question"], inputs["response"], inputs["rows"]
    if not rows:
        return response
    # Model queries are bounded independently of local BM25. Preserve the
    # actual request when background material precedes a short final question.
    remote_query = question if len(question) <= 4000 else question[:1200] + "\n" + question[-2799:]
    lexical, vector_scores = await asyncio.gather(
        asyncio.to_thread(rank_texts, question, [row.content_with_weight for row in rows]),
        _rank_vectors(inputs, remote_query, similarity_threshold),
    )
    scores = dict(lexical)
    fused = Counter()
    for rank, (index, _) in enumerate(lexical, 1):
        if not vector_scores or vector_weight < 1:
            fused[index] += (1 - vector_weight if vector_scores else 1) / (60 + rank)
    for rank, (index, _) in enumerate(sorted(vector_scores.items(), key=lambda pair: -pair[1]), 1):
        fused[index] += vector_weight / (60 + rank)
    ordered = sorted(fused, key=lambda index: (-fused[index], index))
    if distinct_excerpts:
        # Duplicate imports must not consume the eight shared evidence slots or
        # crowd distinct passages out of the paid rerank shortlist.
        unique = {}
        for index in ordered:
            unique.setdefault(rows[index].content_with_weight.strip(), index)
        ordered = list(unique.values())
    rerank_scores = {}
    if inputs["rerank"] and ordered:
        # A fixed shortlist keeps paginated searches stable and caps provider cost.
        shortlist = ordered[:40]
        response["rerank"] = {"status": "failed", "model": inputs["rerank"]["model_name"], "candidates": len(shortlist)}
        try:
            ranked = await rerank_documents(remote_query,
                [rows[index].content_with_weight[:4000] for index in shortlist], **inputs["rerank"])
            rerank_scores = {shortlist[index]: score for index, score in ranked.items()}
            ordered = sorted(shortlist, key=lambda index: (-rerank_scores[index], -fused[index], index)) + ordered[40:]
            response["rerank"]["status"] = "applied"
        except RerankError:
            response["warnings"].append("重排失败，保留原始检索排序")
    response["total"] = len(ordered)
    aggregates = Counter(rows[index].doc_id for index in ordered)
    names = {row.doc_id: row.filename for row in rows}
    response["doc_aggs"] = [{"doc_id": key, "doc_name": names[key], "count": count} for key, count in aggregates.items()]
    for index in ordered[offset:offset + limit]:
        chunk = rows[index]
        response["chunks"].append({"chunk_id": chunk.id, "content_with_weight": chunk.content_with_weight,
            "doc_id": chunk.doc_id, "docnm_kwd": chunk.filename, "kb_id": chunk.kb_id, "doc_type_kwd": chunk.doc_type_kwd,
            "similarity": round(fused[index], 6), "term_similarity": round(scores.get(index, 0), 5),
            "vector_similarity": round(vector_scores.get(index, 0), 5),
            "rerank_score": rerank_scores.get(index),
            "position": chunk.position_info or {}, "index_version": chunk.version or 0, "chunk_order": chunk.chunk_order})
    return response


async def retrieve_documents(db, question, kb_ids, *, project_id=None, doc_ids=None, limit=8,
                             offset=0, vector_weight=0.3, similarity_threshold=0.2,
                             allow_embedding=True, allow_rerank=True):
    inputs = await load_retrieval_inputs(db, question, kb_ids, project_id=project_id, doc_ids=doc_ids,
        vector_weight=vector_weight, allow_embedding=allow_embedding, allow_rerank=allow_rerank)
    return await rank_retrieval_inputs(inputs, limit=limit, offset=offset,
        vector_weight=vector_weight, similarity_threshold=similarity_threshold)
