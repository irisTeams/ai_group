"""Bounded core facts plus scoped, source-addressable historical recall."""
import asyncio
import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import or_, select

from app.models.memory import Decision, MemoryItem, Project, ProjectSession, utcnow
from app.models.orm import SessionMessage
from app.models.research import EvidenceItem, ResearchRun
from app.repositories.memory import decision_public, get_memory_settings, project_public
from app.repositories.memory_history import (
    eligible_turn, excluded_memory_rounds, expand_history_exclusions, private_project_rounds, suppressed_rounds,
)
from app.repositories.research import ranked_evidence
from app.repositories.message_edits import visible_message, visible_run
from app.services.documents.retrieval import retrieve_documents
from app.services.documents.text_search import candidate_terms, rank_texts
from app.services.projects.changes import decision_changes
from app.services.projects.document_scope import excluded_document_rounds, resolve_document_scope
from app.services.projects.memory_context import context_prompt, select_memories
from app.services.projects.memory_policy import explicit_request, protected_statement


async def recall_project_history(db, project_id, query, exclude_session_id=None, limit=6, *, blocked=None):
    query = query[:1000]
    query_terms = candidate_terms(query)
    if not query_terms:
        return []
    if blocked is None:
        project = await db.get(Project, project_id)
        blocked = await suppressed_rounds(db, [project_id])
        blocked |= await private_project_rounds(db, project_id, session_id=exclude_session_id)
        blocked |= await excluded_memory_rounds(db, project)
        blocked |= await excluded_document_rounds(db, project)
        blocked = await expand_history_exclusions(db, project_id, blocked, session_id=exclude_session_id)
    # Restrict in SQL before ranking. A local project cannot recall another project's text.
    statement = eligible_turn(select(SessionMessage.id, SessionMessage.session_id, SessionMessage.round,
                                     SessionMessage.created_at, SessionMessage.type, SessionMessage.model_id,
                                     SessionMessage.content, SessionMessage.metadata_["status"].as_string().label("status"))
                              .join(ProjectSession, ProjectSession.session_id == SessionMessage.session_id)
                              .where(ProjectSession.project_id == project_id, ProjectSession.use_memory.is_(True),
                                     visible_message()))
    if exclude_session_id:
        statement = statement.where(SessionMessage.session_id != exclude_session_id)
    statement = statement.where(or_(*[SessionMessage.content.contains(term, autoescape=True) for term in query_terms]))
    rows = await db.execute(statement.order_by(SessionMessage.created_at.desc(), SessionMessage.id).limit(1000))
    records = [item for item in rows if (item.session_id, item.round) not in blocked
               and item.content.strip() and item.status not in
               {"streaming", "failed", "cancelled", "interrupted"}]
    hits = []
    seen_rounds = set()
    texts = [item.content for item in records]
    ranking = (await asyncio.to_thread(rank_texts, query, texts)
               if sum(map(len, texts)) > 16000 else rank_texts(query, texts))
    for index, score in ranking:
        item = records[index]
        if (item.session_id, item.round) in seen_rounds:
            continue
        seen_rounds.add((item.session_id, item.round))
        # Keep the query-bearing original window, with explicit offsets when it is long.
        folded = item.content.casefold()
        positions = [folded.find(term) for term in query_terms]
        position = min((value for value in positions if value >= 0), default=0)
        start = max(0, position - 250)
        end = min(len(item.content), start + 2200)
        hits.append({"message_id": item.id, "session_id": item.session_id, "round": item.round,
                     "role": item.type, "model_id": item.model_id, "content": item.content[start:end],
                     "offset_start": start, "offset_end": end, "truncated": start > 0 or end < len(item.content),
                     "score": round(score, 4), "created_at": item.created_at.isoformat()})
        if len(hits) >= limit:
            break
    return hits


async def build_context_snapshot(db, session_id, question, options, *, defer_documents=False):
    link = await db.get(ProjectSession, session_id)
    settings = await get_memory_settings(db)
    project = await db.get(Project, link.project_id) if link and link.project_id else None
    if project:
        if project.archived:
            raise HTTPException(400, "项目已归档，请恢复后继续讨论")
        if options.get("web_search") and not project.allow_web_search:
            raise HTTPException(400, "此项目禁止联网搜索，请调整项目设置或关闭联网")
        if project.allowed_model_ids and not set(options.get("model_ids", [])).issubset(project.allowed_model_ids):
            raise HTTPException(400, "所选模型不在此项目允许的模型范围内")
    scopes = [project.id] if project else []
    if not project or project.include_personal:
        scopes.append("personal")
    enabled = settings.enabled and (not link or link.use_memory)
    blocked = await suppressed_rounds(db, [project.id] if project else ["personal"],
                                      session_id=None if project else session_id)
    blocked |= await excluded_memory_rounds(db, project, session_id, enabled=enabled)
    selected_ids = await resolve_document_scope(db, project, options.get("knowledge_base_ids"))
    blocked |= await excluded_document_rounds(db, project, session_id, selected_ids)
    if project and enabled:
        blocked |= await private_project_rounds(db, project.id, session_id=session_id)
    blocked = await expand_history_exclusions(db, project.id if project else None, blocked, session_id=session_id)
    snapshot = {"schema_version": 2, "captured_at": utcnow().isoformat(timespec="microseconds") + "Z",
                "memory_enabled": enabled,
                "auto_capture_enabled": enabled and settings.suggest_after_run,
                "history_shareable": enabled and not protected_statement(question),
                "project": project_public(project) if project else None,
                "core_memories": [], "decisions": [], "history": [], "changes": [],
                "documents": [], "document_retrieval": {"method": "keyword", "warnings": [], "total": 0},
                "excluded_history_rounds": [{"session_id": sid, "round": round_no} for sid, round_no in sorted(blocked)],
                "knowledge_base_ids": selected_ids,
                "history_method": "关键词召回；最多检查 1000 条匹配消息，返回 6 个原文片段"}
    request = explicit_request(question)
    if request:
        snapshot["memory_request"] = request
    if selected_ids and not defer_documents:
        retrieved = await retrieve_documents(db, question, selected_ids, project_id=project.id if project else None,
                                             limit=8, allow_embedding=False, allow_rerank=False)
        snapshot["documents"] = retrieved["chunks"]
        snapshot["document_retrieval"] = {key: retrieved[key] for key in
                                          ("method", "warnings", "total", "candidate_limit", "truncated")}
    if not enabled:
        return snapshot
    items = (await db.scalars(select(MemoryItem).where(MemoryItem.scope_key.in_(scopes),
             MemoryItem.status == "confirmed", or_(MemoryItem.expires_at.is_(None), MemoryItem.expires_at > utcnow()))
             .order_by(MemoryItem.kind, MemoryItem.created_at, MemoryItem.id))).all()
    snapshot["core_memories"], snapshot["memory_selection"] = await select_memories(items, question, options)
    if project:
        decisions = (await db.scalars(select(Decision).where(Decision.project_id == project.id,
                     Decision.status.in_(("active", "revisit", "completed"))).order_by(Decision.updated_at.desc()))).all()
        snapshot["decisions"] = [decision_public(item) for item in decisions]
        if settings.recall_history and link.recall_history:
            snapshot["history"] = await recall_project_history(db, project.id, question, session_id, blocked=blocked)
        prior = await db.scalar(select(ResearchRun.context_snapshot).join(ProjectSession,
            ProjectSession.session_id == ResearchRun.session_id).where(
                ProjectSession.project_id == project.id, visible_run(),
                ResearchRun.context_snapshot["memory_enabled"].as_boolean().is_(True),
                ResearchRun.context_snapshot["project"]["id"].as_string() == project.id)
            # MySQL DATETIME may store only whole seconds. The snapshot clock
            # disambiguates independent sessions too. Older runs fall back to
            # round order within the same timestamp.
            .order_by(ResearchRun.created_at.desc(), ResearchRun.context_snapshot["captured_at"].as_string().desc(),
                      ResearchRun.round.desc(), ResearchRun.id).limit(1))
        if prior:
            if prior["project"]["version"] != project.version:
                for key, value in project.profile.items():
                    old_value = prior["project"].get("profile", {}).get(key, "")
                    if value != old_value:
                        snapshot["changes"].append({"type": "project", "field": key, "before": old_value, "after": value})
            old_items = {item["id"]: item for item in prior.get("core_memories", [])}
            for item in snapshot["core_memories"]:
                old = old_items.pop(item["id"], None)
                if not old and prior.get("memory_selection", {}).get("omitted"):
                    continue  # A different query can bring an existing item back into view.
                if not old or old["version"] != item["version"]:
                    snapshot["changes"].append({"type": "memory", "id": item["id"], "topic": item["topic"],
                                                "version": item["version"], "change": "updated" if old else "added"})
            # A lower context budget is not a deletion.
            for item_id in sorted(old_items.keys() - {item.id for item in items}):
                snapshot["changes"].append({"type": "memory", "id": item_id, "change": "removed"})
            snapshot["changes"].extend(decision_changes(prior.get("decisions", []), snapshot["decisions"]))
    return snapshot


async def persist_document_evidence(db, run):
    snapshot = run.context_snapshot or {}
    for rank, item in enumerate(snapshot.get("documents", []), 1):
        source_id = "D" + hashlib.sha256(f"{run.id}:document:{item['chunk_id']}:{item['index_version']}".encode()).hexdigest()[:12]
        content = item["content_with_weight"]
        db.add(EvidenceItem(id=source_id, run_id=run.id, model_id="shared", kind="document",
                           title=item["docnm_kwd"], excerpt=content, url="",
                           content_hash=hashlib.sha256(content.encode()).hexdigest(),
                           locator={**{key: value for key, value in item.items() if key != "content_with_weight"},
                                    "retrieval_rank": rank}))
    await db.flush()


async def persist_context_evidence(db, run):
    """Source records are immutable once generation begins."""
    snapshot = run.context_snapshot or {}
    records = []
    await persist_document_evidence(db, run)
    if not snapshot.get("memory_enabled"):
        await db.flush()
        return
    project = snapshot.get("project")
    if project:
        records.append(("project", project["id"], project["version"], project["name"],
                        json.dumps(project["profile"], ensure_ascii=False), {"project_id": project["id"]}))
    for item in snapshot.get("core_memories", []):
        records.append(("memory", item["id"], item["version"], item["topic"], item["content"],
                        {"scope_key": item["scope_key"], "sources": item["sources"]}))
    for item in snapshot.get("decisions", []):
        records.append(("decision", item["id"], item["version"], item["title"],
                        json.dumps({key: item[key] for key in ("choice", "rationale", "review_condition", "milestones")}, ensure_ascii=False),
                        {"project_id": item["project_id"], "sources": item["sources"]}))
    for rank, item in enumerate(snapshot.get("history", []), 1):
        records.append(("history", item["message_id"], 1, f"历史消息 · 第 {item['round']} 轮", item["content"],
                        {**{key: value for key, value in item.items() if key != "content"}, "retrieval_rank": rank}))
    for rank, (kind, record_id, version, title, content, locator) in enumerate(records, 1):
        prefix = "H" if kind == "history" else "M"
        source_id = prefix + hashlib.sha256(f"{run.id}:{kind}:{record_id}:{version}".encode()).hexdigest()[:12]
        db.add(EvidenceItem(id=source_id, run_id=run.id, model_id="shared", kind="history" if kind == "history" else "memory",
                            title=title, excerpt=content, url="", content_hash=hashlib.sha256(content.encode()).hexdigest(),
                            locator={"record_type": kind, "record_id": record_id, "version": version,
                                     "retrieval_rank": rank, **locator}))
    await db.flush()


async def shared_context_sources(db, run_id):
    items = (await db.scalars(select(EvidenceItem).where(EvidenceItem.run_id == run_id,
             EvidenceItem.model_id == "shared").order_by(EvidenceItem.id))).all()
    return ranked_evidence(items)
