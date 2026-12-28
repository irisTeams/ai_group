"""Prepare a run's shared document evidence before any dialogue model starts."""
import asyncio

from sqlalchemy import delete, select

from app.models.document_index import DocumentIndex
from app.models.memory import Project
from app.models.orm import Chunk, Document, KnowledgeBase
from app.models.research import EvidenceItem, ResearchRun
from app.services.discussion.run_requests import lock_session
from app.services.documents.retrieval import load_retrieval_inputs, rank_retrieval_inputs
from app.services.projects.context import persist_document_evidence
from app.services.projects.document_scope import current_document_scope, excluded_document_rounds


async def _recheck_history(db, run, snapshot, project_id, allowed):
    """A remote ranker may have been pending while a previous source was withdrawn."""
    if run.round <= 1 and not snapshot.get("history"):
        return snapshot
    project = await db.get(Project, project_id) if project_id else None
    blocked = await excluded_document_rounds(db, project, run.session_id, allowed)
    previous = {(item["session_id"], item["round"]) for item in snapshot.get("excluded_history_rounds", [])}
    if blocked.issubset(previous):
        return snapshot
    from app.repositories.memory_history import expand_history_exclusions
    excluded = await expand_history_exclusions(db, project_id, previous | blocked, session_id=run.session_id)
    excluded.discard((run.session_id, run.round))
    history = []
    removed_ids = []
    for item in snapshot.get("history", []):
        if (item["session_id"], item["round"]) in excluded:
            removed_ids.append(item["message_id"])
        else:
            history.append(item)
    if removed_ids:
        await db.execute(delete(EvidenceItem).where(
            EvidenceItem.run_id == run.id, EvidenceItem.kind == "history",
            EvidenceItem.locator["record_id"].as_string().in_(removed_ids)
        ).execution_options(synchronize_session=False))
    return {**snapshot, "history": history,
            "excluded_history_rounds": [{"session_id": sid, "round": number} for sid, number in sorted(excluded)]}


async def prepare_run_documents(db, run, cancellation_token):
    snapshot = run.context_snapshot or {}
    original_ids = snapshot.get("knowledge_base_ids", [])
    project_id = (snapshot.get("project") or {}).get("id")
    if not original_ids:
        return
    scope = await current_document_scope(db, run.session_id, project_id, original_ids)
    inputs = await load_retrieval_inputs(db, run.question, scope)
    # In particular, no session/run row lock or pooled DB connection during paid HTTP calls.
    await db.commit()
    task = asyncio.create_task(rank_retrieval_inputs(inputs, distinct_excerpts=True))
    cancellation_token.link_future(task)
    retrieved = await task
    if cancellation_token.is_cancelled():
        raise asyncio.CancelledError()

    await lock_session(db, run.session_id)
    await db.refresh(run, with_for_update=True)
    latest = await db.scalar(select(ResearchRun.id).where(ResearchRun.session_id == run.session_id)
                            .order_by(ResearchRun.round.desc()).limit(1).with_for_update())
    if run.status != "running" or latest != run.id:
        raise asyncio.CancelledError()
    # Settings or sources can change while the service responds. Never widen the accepted scope.
    allowed = await current_document_scope(db, run.session_id, project_id, scope)
    chunks = retrieved["chunks"]
    valid_rows = (await db.execute(select(Chunk.id, DocumentIndex.version)
        .join(Document, Document.id == Chunk.doc_id).join(KnowledgeBase, KnowledgeBase.id == Chunk.kb_id)
        .outerjoin(DocumentIndex, DocumentIndex.doc_id == Document.id)
        .where(Chunk.id.in_([item["chunk_id"] for item in chunks]), Chunk.kb_id.in_(allowed),
               Chunk.available_int.is_(True), KnowledgeBase.enabled.is_(True), Document.status == "已索引"))).all() if chunks else []
    valid = {(chunk_id, version or 0) for chunk_id, version in valid_rows}
    filtered = [item for item in chunks if (item["chunk_id"], item["index_version"]) in valid]
    checked = await _recheck_history(db, run, snapshot, project_id, allowed)
    if len(filtered) != len(chunks) or len(allowed) != len(original_ids) or checked is not snapshot:
        retrieved["warnings"].append("资料范围或索引已变化，已移除本轮不可用片段")
    run.context_snapshot = {**checked, "documents": filtered, "document_retrieval": {
        key: retrieved[key] for key in ("method", "warnings", "total", "candidate_limit", "truncated", "rerank")}}
    await db.execute(delete(EvidenceItem).where(EvidenceItem.run_id == run.id, EvidenceItem.kind == "document"))
    await persist_document_evidence(db, run)
    await db.commit()
