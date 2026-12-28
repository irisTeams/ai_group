"""Project context, editable memory, decisions and reviewable change history."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.memory import (
    ConfirmMemory, Decision, DecisionInput, ExtractMemories, MemoryInput, MemoryItem,
    MemorySettingsInput, MemoryUpdate, Project, ProjectInput, ProjectSession, RecordVersion,
    RestoreInput, SessionContextInput, VersionInput,
)
from app.models.orm import Session
from app.repositories.memory import (
    CORE_CHAR_LIMIT, append_version, archive_memory, confirm_memory, decision_public, forget_memory, get_memory_settings,
    memory_public, project_public, required, save_decision, save_memory, save_project,
    session_context, set_session_context, settings_public, stamp, versioned_update,
)
from app.services.projects.memory_candidates import extract_candidates
from app.services.projects.context import recall_project_history

router = APIRouter(prefix="/api", tags=["projects and memory"])


@router.get("/projects")
async def list_projects(db: AsyncSession = Depends(get_db)):
    items = (await db.scalars(select(Project).order_by(Project.updated_at.desc()))).all()
    return {"items": [project_public(item) for item in items]}


@router.post("/projects", status_code=201)
async def create_project(data: ProjectInput, db: AsyncSession = Depends(get_db)):
    return project_public(await save_project(db, data))


@router.put("/projects/{project_id}")
async def update_project(project_id: str, data: ProjectInput, db: AsyncSession = Depends(get_db)):
    return project_public(await save_project(db, data, project_id))


@router.get("/projects/{project_id}/history")
async def search_project_history(project_id: str, query: str = Query(min_length=1, max_length=500),
                                 db: AsyncSession = Depends(get_db)):
    await required(db, Project, project_id)
    return {"items": await recall_project_history(db, project_id, query)}


@router.get("/sessions/{session_id}/context")
async def get_context(session_id: str, db: AsyncSession = Depends(get_db)):
    await required(db, Session, session_id)
    return await session_context(db, session_id)


@router.put("/sessions/{session_id}/context")
async def update_context(session_id: str, data: SessionContextInput, db: AsyncSession = Depends(get_db)):
    return await set_session_context(db, session_id, data)


@router.get("/memory/settings")
async def read_settings(db: AsyncSession = Depends(get_db)):
    return settings_public(await get_memory_settings(db))


@router.put("/memory/settings")
async def update_settings(data: MemorySettingsInput, db: AsyncSession = Depends(get_db)):
    settings = await get_memory_settings(db)
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(settings, key, value)
    await db.flush()
    return settings_public(settings)


@router.get("/memory/items")
async def list_memories(scope_key: str = "personal", db: AsyncSession = Depends(get_db)):
    if scope_key != "personal":
        await required(db, Project, scope_key)
    items = (await db.scalars(select(MemoryItem).where(MemoryItem.scope_key == scope_key,
             MemoryItem.status != "forgotten").order_by(MemoryItem.updated_at.desc()))).all()
    confirmed = {item.active_topic: item for item in items if item.active_topic}
    from app.repositories.memory import topic_key
    result = []
    for item in items:
        public = memory_public(item)
        conflict = confirmed.get(topic_key(item.topic)) if item.status == "candidate" else None
        public["conflict"] = memory_public(conflict) if conflict else None
        result.append(public)
    used = sum(len(item["topic"]) + len(item["content"]) for item in result
               if item["status"] == "confirmed" and not item["expired"])
    return {"items": result, "core_char_limit": CORE_CHAR_LIMIT, "core_char_used": used}


@router.post("/memory/items", status_code=201)
async def create_memory(data: MemoryInput, db: AsyncSession = Depends(get_db)):
    return memory_public(await save_memory(db, data))


@router.put("/memory/items/{item_id}")
async def update_memory(item_id: str, data: MemoryUpdate, db: AsyncSession = Depends(get_db)):
    return memory_public(await save_memory(db, data, item_id))


@router.post("/memory/items/{item_id}/confirm")
async def confirm_candidate(item_id: str, data: ConfirmMemory, db: AsyncSession = Depends(get_db)):
    return memory_public(await confirm_memory(db, item_id, data))


@router.post("/memory/items/{item_id}/archive")
async def archive_item(item_id: str, data: VersionInput, db: AsyncSession = Depends(get_db)):
    return memory_public(await archive_memory(db, item_id, data.expected_version))


@router.post("/memory/items/{item_id}/reject")
async def reject_candidate(item_id: str, data: VersionInput, db: AsyncSession = Depends(get_db)):
    item = await required(db, MemoryItem, item_id, lock=True)
    if item.status != "candidate":
        raise HTTPException(409, "只有候选记忆可以驳回")
    await versioned_update(db, MemoryItem, item, {"status": "rejected"}, data.expected_version)
    await append_version(db, "memory", item, memory_public, "用户驳回候选")
    return memory_public(item)


@router.delete("/memory/items/{item_id}")
async def forget_item(item_id: str, expected_version: int = Query(ge=1), db: AsyncSession = Depends(get_db)):
    await forget_memory(db, item_id, expected_version)
    return {"message": "已遗忘；后续上下文排除该记忆及其原来源轮次。原始聊天与运行审计保留。"}


@router.post("/memory/extract")
async def extract_memory(data: ExtractMemories, db: AsyncSession = Depends(get_db)):
    await required(db, Session, data.session_id)
    settings = await get_memory_settings(db)
    if not settings.enabled:
        raise HTTPException(400, "请先在设置中开启记忆")
    items = await extract_candidates(db, data.session_id, data.model_id, data.round)
    return {"items": [memory_public(item) for item in items]}


@router.get("/projects/{project_id}/decisions")
async def list_decisions(project_id: str, db: AsyncSession = Depends(get_db)):
    await required(db, Project, project_id)
    items = (await db.scalars(select(Decision).where(Decision.project_id == project_id)
                             .order_by(Decision.updated_at.desc()))).all()
    return {"items": [decision_public(item) for item in items]}


@router.post("/projects/{project_id}/decisions", status_code=201)
async def create_decision(project_id: str, data: DecisionInput, db: AsyncSession = Depends(get_db)):
    return decision_public(await save_decision(db, project_id, data))


@router.put("/projects/{project_id}/decisions/{decision_id}")
async def update_decision(project_id: str, decision_id: str, data: DecisionInput, db: AsyncSession = Depends(get_db)):
    return decision_public(await save_decision(db, project_id, data, decision_id))


ENTITY_MODELS = {"project": Project, "memory": MemoryItem, "decision": Decision}


@router.get("/records/{entity_type}/{entity_id}/versions")
async def versions(entity_type: str, entity_id: str, db: AsyncSession = Depends(get_db)):
    if entity_type not in ENTITY_MODELS:
        raise HTTPException(404, "记录类型不存在")
    await required(db, ENTITY_MODELS[entity_type], entity_id)
    records = (await db.scalars(select(RecordVersion).where(RecordVersion.entity_type == entity_type,
               RecordVersion.entity_id == entity_id).order_by(RecordVersion.version.desc()))).all()
    return {"items": [{"version": item.version, "snapshot": item.snapshot, "reason": item.reason,
                       "created_at": stamp(item.created_at)} for item in records]}


@router.post("/records/{entity_type}/{entity_id}/restore")
async def restore_record(entity_type: str, entity_id: str, data: RestoreInput, db: AsyncSession = Depends(get_db)):
    if entity_type not in ENTITY_MODELS:
        raise HTTPException(404, "记录类型不存在")
    current = await required(db, ENTITY_MODELS[entity_type], entity_id)
    revision = await db.scalar(select(RecordVersion).where(RecordVersion.entity_type == entity_type,
                 RecordVersion.entity_id == entity_id, RecordVersion.version == data.restore_version))
    if not revision or entity_type == "memory" and current.status == "forgotten":
        raise HTTPException(404, "该版本不存在或已经遗忘")
    snapshot = revision.snapshot
    schema = {"project": ProjectInput, "memory": MemoryUpdate, "decision": DecisionInput}[entity_type]
    values = {key: value for key, value in snapshot.items() if key in schema.model_fields}
    values["expected_version"] = data.expected_version
    if entity_type != "project":
        values["source_message_ids"] = [source["message_id"] for source in snapshot.get("sources", [])]
    if entity_type == "memory":
        values["status"] = "candidate"  # Restoring old facts always requires a fresh confirmation.
        item = await save_memory(db, schema(**values), entity_id)
        return memory_public(item)
    if entity_type == "project":
        return project_public(await save_project(db, schema(**values), entity_id))
    return decision_public(await save_decision(db, current.project_id, schema(**values), entity_id))
