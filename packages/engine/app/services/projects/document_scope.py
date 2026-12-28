"""Resolve the allowed knowledge bases and prevent recall of withdrawn evidence."""
from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select

from app.models.document_index import DocumentIndex
from app.models.memory import Project, ProjectSession
from app.models.orm import Chunk, Document, KnowledgeBase
from app.models.research import EvidenceItem, ResearchRun


async def resolve_document_scope(db, project, requested: list[str] | None) -> list[str]:
    """An omitted scope inherits the project. An explicit empty list means no retrieval."""
    inherited = list(project.knowledge_base_ids or []) if project else []
    if requested is None:
        return inherited
    selected = list(dict.fromkeys(requested))
    if project and not set(selected).issubset(inherited):
        raise HTTPException(400, "所选资料不在此项目的知识库范围内")
    if selected:
        active = set(await db.scalars(select(KnowledgeBase.id).where(
            KnowledgeBase.id.in_(selected), KnowledgeBase.enabled.is_(True))))
        if active != set(selected):
            raise HTTPException(400, "所选知识库已停用或删除，请重新选择参考资料")
    return selected


async def current_document_scope(db, session_id: str, project_id: str | None, selected: list[str]) -> list[str]:
    """A relink, archive or project edit during retrieval may narrow the accepted scope."""
    link = await db.get(ProjectSession, session_id, populate_existing=True)
    if (link.project_id if link else None) != project_id:
        raise HTTPException(409, "本轮准备期间会话所属项目已变更，请确认项目后重新发送")
    if not project_id:
        return selected
    project = await db.get(Project, project_id, populate_existing=True)
    if not project or project.archived:
        raise HTTPException(409, "本轮准备期间项目已归档或移除，请确认项目后重新发送")
    return [item for item in selected if item in (project.knowledge_base_ids or [])]


async def excluded_document_rounds(db, project, session_id=None, selected_ids=None):
    """Only return affected round keys. Never load historical source text to check access."""
    if not project and not session_id:
        return set()
    scope = selected_ids if selected_ids is not None else getattr(project, "knowledge_base_ids", None)
    statement = (select(ResearchRun.session_id, ResearchRun.round)
                 .join(EvidenceItem, EvidenceItem.run_id == ResearchRun.id)
                 .where(EvidenceItem.kind == "document"))
    if project:
        statement = statement.join(ProjectSession, ProjectSession.session_id == ResearchRun.session_id).where(
            ProjectSession.project_id == project.id)
    else:
        statement = statement.where(ResearchRun.session_id == session_id)
    if scope:
        doc_id = EvidenceItem.locator["doc_id"].as_string()
        chunk_id = EvidenceItem.locator["chunk_id"].as_string()
        version = EvidenceItem.locator["index_version"].as_integer()
        statement = (statement
                     .outerjoin(Document, and_(Document.id == doc_id, Document.status == "已索引",
                                               Document.kb_id.in_(scope)))
                     .outerjoin(KnowledgeBase, and_(KnowledgeBase.id == Document.kb_id,
                                                   KnowledgeBase.enabled.is_(True)))
                     .outerjoin(DocumentIndex, DocumentIndex.doc_id == Document.id)
                     .outerjoin(Chunk, and_(Chunk.id == chunk_id, Chunk.doc_id == Document.id,
                                            Chunk.kb_id == Document.kb_id, Chunk.available_int.is_(True)))
                     # Legacy evidence may have no version. Only a known mismatch
                     # invalidates it; availability and scope are always checked.
                     .where(or_(KnowledgeBase.id.is_(None),
                                and_(chunk_id.is_not(None), Chunk.id.is_(None)),
                                func.coalesce(DocumentIndex.version, 0) != version)))
    return {(sid, number) for sid, number in await db.execute(statement.distinct())}
