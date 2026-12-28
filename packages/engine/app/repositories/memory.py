"""Versioned manual and source-validated automatic memory records."""
import re
import unicodedata

from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.models.memory import (
    Decision, MemoryItem, MemorySettings, MemorySuppression, Project, ProjectSession,
    RecordVersion, utcnow,
)
from app.models.orm import KnowledgeBase, ModelConfig, Session, SessionMessage

CORE_CHAR_LIMIT = 12000


def stamp(value):
    return value.isoformat() + "Z" if value else None


def project_public(item):
    return {"id": item.id, "name": item.name, "profile": item.profile, "version": item.version,
            "include_personal": item.include_personal, "allow_web_search": item.allow_web_search,
            "allowed_model_ids": item.allowed_model_ids, "knowledge_base_ids": item.knowledge_base_ids,
            "archived": item.archived, "created_at": stamp(item.created_at), "updated_at": stamp(item.updated_at)}


def memory_public(item):
    return {"id": item.id, "scope_key": item.scope_key, "topic": item.topic, "kind": item.kind,
            "content": item.content, "status": item.status, "version": item.version,
            "sources": item.sources, "expires_at": stamp(item.expires_at),
            "origin": "automatic" if any(source.get("capture") == "automatic" for source in item.sources) else "manual",
            "expired": bool(item.expires_at and item.expires_at <= utcnow()),
            "created_at": stamp(item.created_at), "updated_at": stamp(item.updated_at)}


def decision_public(item):
    return {"id": item.id, "project_id": item.project_id, "title": item.title, **item.payload,
            "version": item.version, "status": item.status, "sources": item.sources,
            "created_at": stamp(item.created_at), "updated_at": stamp(item.updated_at)}


def settings_public(item):
    return {"enabled": item.enabled, "recall_history": item.recall_history,
            "suggest_after_run": item.suggest_after_run}


def topic_key(topic):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", topic).casefold()).strip()


async def required(db, model, item_id, lock=False):
    statement = select(model).where(model.id == item_id).execution_options(populate_existing=True)
    if lock:
        statement = statement.with_for_update()
    item = await db.scalar(statement)
    if item is None:
        raise HTTPException(404, "记录不存在")
    return item


async def get_memory_settings(db):
    item = await db.get(MemorySettings, "default", populate_existing=True)
    if item is None:
        try:
            async with db.begin_nested():
                item = MemorySettings(id="default")
                db.add(item)
                await db.flush()
        except IntegrityError:
            item = await db.get(MemorySettings, "default", populate_existing=True)
    return item


async def lock_scope(db, scope_key):
    if scope_key == "personal":
        await get_memory_settings(db)
        await db.scalar(select(MemorySettings).where(MemorySettings.id == "default").with_for_update())
    else:
        await required(db, Project, scope_key, lock=True)


async def append_version(db, entity_type, item, public, reason="用户保存"):
    db.add(RecordVersion(entity_type=entity_type, entity_id=item.id, version=item.version,
                         snapshot=public(item), reason=reason))
    await db.flush()


async def versioned_update(db, model, item, values, expected):
    if expected is None:
        raise HTTPException(422, "修改时必须提供当前版本")
    result = await db.execute(update(model).where(model.id == item.id, model.version == expected)
                              .values(**values, version=expected + 1, updated_at=utcnow())
                              .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise HTTPException(409, "记录已被修改，请刷新后重新确认，未覆盖已有内容")
    await db.refresh(item)
    return item


async def validate_project_links(db, data):
    for model, ids, label in ((KnowledgeBase, data.knowledge_base_ids, "知识库"),
                              (ModelConfig, data.allowed_model_ids, "模型")):
        if ids:
            found = set((await db.scalars(select(model.id).where(model.id.in_(ids)))).all())
            if set(ids) != found:
                raise HTTPException(400, f"选择的{label}已不存在，请刷新后重选")


async def save_project(db, data, project_id=None):
    await validate_project_links(db, data)
    values = data.model_dump(exclude={"expected_version"})
    if project_id:
        item = await required(db, Project, project_id, lock=True)
        await versioned_update(db, Project, item, values, data.expected_version)
    else:
        item = Project(**values)
        db.add(item)
        await db.flush()
    await append_version(db, "project", item, project_public)
    return item


async def source_messages(db, ids, scope_key):
    """Validate provenance before copying text or metadata from a session."""
    sources = []
    for message_id in dict.fromkeys(ids):
        message = await db.get(SessionMessage, message_id)
        if message is None or (message.metadata_ or {}).get('superseded'):
            raise HTTPException(400, "来源消息不存在或已被编辑替换")
        link = await db.get(ProjectSession, message.session_id)
        source_scope = link.project_id if link and link.project_id else "personal"
        if source_scope != scope_key:
            raise HTTPException(400, "来源消息与记录不在同一空间，不能跨项目或写入个人记忆")
        sources.append({"message_id": message.id, "session_id": message.session_id, "round": message.round,
                        "role": message.type, "model_id": message.model_id,
                        "run_id": (message.metadata_ or {}).get("run_id"),
                        "evidence_ids": (message.metadata_ or {}).get("citation_ids", [])})
    return sources


async def check_core_budget(db, scope_key, content, exclude_ids=()):
    statement = select(func.sum(func.char_length(MemoryItem.content) + func.char_length(MemoryItem.topic))).where(
        MemoryItem.scope_key == scope_key, MemoryItem.status == "confirmed",
        or_(MemoryItem.expires_at.is_(None), MemoryItem.expires_at > utcnow()))
    excluded = [item_id for item_id in exclude_ids if item_id]
    if excluded:
        statement = statement.where(MemoryItem.id.not_in(excluded))
    size = await db.scalar(statement) or 0
    if size + len(content) > CORE_CHAR_LIMIT:
        raise HTTPException(400, f"核心记忆超过 {CORE_CHAR_LIMIT} 字符，请精简或归档旧条目")


async def active_conflict(db, scope_key, topic, exclude_id=None):
    statement = select(MemoryItem).where(MemoryItem.scope_key == scope_key,
                                         MemoryItem.active_topic == topic_key(topic))
    if exclude_id:
        statement = statement.where(MemoryItem.id != exclude_id)
    return await db.scalar(statement.execution_options(populate_existing=True))


async def suppress_sources(db, scope_key, sources):
    for source in sources:
        if not source.get("session_id") or not source.get("round"):
            continue
        exists = await db.scalar(select(MemorySuppression).where(
            MemorySuppression.scope_key == scope_key, MemorySuppression.session_id == source["session_id"],
            MemorySuppression.round == source["round"]))
        if not exists and await db.get(Session, source["session_id"]):
            db.add(MemorySuppression(scope_key=scope_key, session_id=source["session_id"], round=source["round"]))
            await db.flush()


async def save_memory(db, data, item_id=None):
    await lock_scope(db, data.scope_key)
    item = await required(db, MemoryItem, item_id, lock=True) if item_id else None
    if item and (item.scope_key != data.scope_key or item.status == "forgotten"):
        raise HTTPException(400, "不能移动记忆作用域或恢复已遗忘的内容")
    if item and data.expected_version != item.version:
        raise HTTPException(409, "记忆已更新，请刷新后重试")
    if len(topic_key(data.topic)) > 100:
        raise HTTPException(422, "请缩短记忆主题")
    if item and data.source_message_ids == [source["message_id"] for source in item.sources]:
        # A manually corrected entry remains editable after its source chat is
        # deleted or replaced. The previous exact quote lives in its revision.
        sources = [{key: value for key, value in source.items() if key not in ("quote", "capture")}
                   for source in item.sources]
    else:
        sources = await source_messages(db, data.source_message_ids, data.scope_key)
    if data.status == "confirmed":
        conflict = await active_conflict(db, data.scope_key, data.topic, item_id)
        if conflict:
            raise HTTPException(409, {"message": "已有同主题事实，请保存为候选并明确替换旧条目",
                                      "conflict_id": conflict.id, "conflict_version": conflict.version})
        if not data.expires_at or data.expires_at > utcnow():
            await check_core_budget(db, data.scope_key, data.topic + data.content, [item_id])
    values = data.model_dump(exclude={"source_message_ids", "expected_version"})
    values.update(sources=sources, active_topic=topic_key(data.topic) if data.status == "confirmed" else None)
    if item:
        if item.status == "confirmed":
            await suppress_sources(db, item.scope_key, item.sources)
        await versioned_update(db, MemoryItem, item, values, data.expected_version)
    else:
        item = MemoryItem(**values)
        db.add(item)
        await db.flush()
    await append_version(db, "memory", item, memory_public)
    return item


async def save_automatic_memory(db, data, baseline, quote, *, current_turn=False):
    """Caller holds the scope lock; never overwrite intervening user changes."""
    key = topic_key(data.topic)
    current = await active_conflict(db, data.scope_key, data.topic)
    expected = baseline.get(key)
    actual = (current.id, current.version) if current else None
    if actual != expected:
        return None
    if current and not any(source.get("capture") == "automatic" for source in current.sources):
        # A user-edited or confirmed record takes precedence, including over
        # model extractions made in a much later conversation.
        return None
    duplicate = await db.scalar(select(MemoryItem.id).where(
        MemoryItem.scope_key == data.scope_key, MemoryItem.status == "confirmed",
        MemoryItem.content == data.content))
    if duplicate:
        return None
    sources = await source_messages(db, data.source_message_ids, data.scope_key)
    for source in sources:
        source.update(capture="automatic", quote=quote)
    if current:
        if topic_key(current.content) == topic_key(data.content):
            return None
        source = await db.get(SessionMessage, data.source_message_ids[0])
        previous = [await db.get(SessionMessage, item["message_id"]) for item in current.sources]
        for item in previous:
            if not item:
                continue
            # MySQL installations commonly persist second-resolution DATETIME.
            # Within a conversation round order is authoritative. Across chats
            # a timestamp tie is safe for a live update, not a historical retry.
            if item.session_id == source.session_id:
                if item.round >= source.round:
                    return None
            elif item.created_at > source.created_at or item.created_at == source.created_at and not current_turn:
                return None
    await check_core_budget(db, data.scope_key, data.topic + data.content, [current.id] if current else [])
    values = data.model_dump(exclude={"source_message_ids"})
    values.update(sources=sources, active_topic=key)
    if current:
        await suppress_sources(db, current.scope_key, current.sources)
        await versioned_update(db, MemoryItem, current, values, current.version)
    else:
        current = MemoryItem(**values)
        db.add(current)
        await db.flush()
    await append_version(db, "memory", current, memory_public, "自动提取并记录")
    baseline[key] = (current.id, current.version)
    return current


async def confirm_memory(db, item_id, data):
    item = await required(db, MemoryItem, item_id)
    await lock_scope(db, item.scope_key)
    await db.refresh(item)
    if item.status != "candidate" or item.version != data.expected_version:
        raise HTTPException(409, "候选状态已改变，请刷新后重新确认")
    if item.expires_at and item.expires_at <= utcnow():
        raise HTTPException(409, "候选记忆已经过期，请先修改有效期")
    conflict = await active_conflict(db, item.scope_key, item.topic, item.id)
    if conflict and (data.replace_id != conflict.id or data.replace_version != conflict.version):
        raise HTTPException(409, {"message": "确认前须明确选择要替换的同主题事实",
                                  "conflict_id": conflict.id, "conflict_version": conflict.version})
    if data.replace_id and (not conflict or data.replace_id != conflict.id):
        raise HTTPException(409, "待替换的记忆已改变，请重新确认")
    await check_core_budget(db, item.scope_key, item.topic + item.content, [item.id, data.replace_id])
    if conflict:
        await suppress_sources(db, conflict.scope_key, conflict.sources)
        await versioned_update(db, MemoryItem, conflict, {"status": "archived", "active_topic": None}, conflict.version)
        await append_version(db, "memory", conflict, memory_public, "用户确认替换")
    await versioned_update(db, MemoryItem, item,
                           {"status": "confirmed", "active_topic": topic_key(item.topic),
                            "sources": [{key: value for key, value in source.items() if key not in ("quote", "capture")}
                                        for source in item.sources]}, data.expected_version)
    await append_version(db, "memory", item, memory_public, "用户确认候选")
    return item


async def archive_memory(db, item_id, expected_version):
    item = await required(db, MemoryItem, item_id)
    await lock_scope(db, item.scope_key)
    await db.refresh(item)
    if item.status != "confirmed" or item.version != expected_version:
        raise HTTPException(409, "记忆状态已改变，请刷新后重试")
    await suppress_sources(db, item.scope_key, item.sources)
    await versioned_update(db, MemoryItem, item, {"status": "archived", "active_topic": None}, expected_version)
    await append_version(db, "memory", item, memory_public, "用户归档，停止在新对话中使用")
    return item


async def forget_memory(db, item_id, expected_version):
    item = await required(db, MemoryItem, item_id)
    await lock_scope(db, item.scope_key)
    await db.refresh(item)
    await suppress_sources(db, item.scope_key, item.sources)
    await versioned_update(db, MemoryItem, item, {"content": "", "topic": "已遗忘", "sources": [],
                            "active_topic": None, "status": "forgotten", "expires_at": None}, expected_version)
    # Remove memory revision contents too; existing chats/run audits are separate records.
    await db.execute(delete(RecordVersion).where(RecordVersion.entity_type == "memory",
                                                RecordVersion.entity_id == item.id))
    await append_version(db, "memory", item, memory_public, "用户遗忘；后续召回排除原来源轮次")


async def save_decision(db, project_id, data, decision_id=None):
    await required(db, Project, project_id, lock=True)
    sources = await source_messages(db, data.source_message_ids, project_id)
    payload = data.model_dump(exclude={"title", "status", "source_message_ids", "expected_version"})
    values = {"title": data.title, "status": data.status, "payload": payload, "sources": sources}
    if decision_id:
        item = await required(db, Decision, decision_id, lock=True)
        if item.project_id != project_id:
            raise HTTPException(404, "此项目中没有该决策")
        await versioned_update(db, Decision, item, values, data.expected_version)
    else:
        item = Decision(project_id=project_id, **values)
        db.add(item)
        await db.flush()
    await append_version(db, "decision", item, decision_public)
    return item


async def session_context(db, session_id):
    link = await db.get(ProjectSession, session_id)
    return {"project_id": link.project_id if link else None,
            "use_memory": link.use_memory if link else True,
            "recall_history": link.recall_history if link else True}


async def set_session_context(db, session_id, data):
    session = await required(db, Session, session_id, lock=True)
    if session.is_discussing:
        raise HTTPException(409, "请等待本轮结束后调整上下文设置")
    link = await db.get(ProjectSession, session_id)
    previous_project = link.project_id if link else None
    changes = data.model_dump(exclude_unset=True)
    project_id = changes.get("project_id", previous_project)
    if previous_project != project_id and session.message_count:
        raise HTTPException(409, "已有消息的会话不能更换项目，请在目标项目中新建会话")
    if project_id and project_id != previous_project:
        project = await required(db, Project, project_id)
        if project.archived:
            raise HTTPException(400, "项目已归档，请先恢复项目")
    if not link:
        link = ProjectSession(session_id=session_id)
        db.add(link)
    for key, value in changes.items():
        setattr(link, key, value)
    await db.flush()
    return await session_context(db, session_id)
