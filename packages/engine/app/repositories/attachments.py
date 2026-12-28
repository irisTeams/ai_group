from fastapi import HTTPException
from sqlalchemy import select
from app.models.attachments import AttachmentIndex, AttachmentReadCache, ChatAttachment
from app.services.attachments.policy import MAX_FILES, estimate_tokens


def describe(item):
    return {"id": item.id, "name": item.filename, "kind": item.kind,
            "mime_type": item.mime_type, "size": item.size, "estimated_tokens": estimate_tokens(item)}


async def resolve(db, ids, *, unbound=False, allowed_message_id=None):
    if len(ids) > MAX_FILES or len(set(ids)) != len(ids):
        raise HTTPException(400, "每条消息最多 6 个附件，不能重复添加")
    if not ids:
        return []
    query = select(ChatAttachment).where(ChatAttachment.id.in_(ids)).order_by(ChatAttachment.id)
    if unbound:
        query = query.with_for_update()
    items = {item.id: item for item in (await db.scalars(query)).all()}
    if any(key not in items for key in ids):
        raise HTTPException(404, "附件已不存在，请重新上传")
    if unbound and any(item.message_id and item.message_id != allowed_message_id for item in items.values()):
        raise HTTPException(409, "附件已用于其他消息，请重新上传")
    return [items[key] for key in ids]


async def history_files(db, by_message: dict[str, list[str]]) -> dict[str, list]:
    """Read manifests only. Binary images and parsed books can be much larger than a prompt."""
    attachments = {}
    message_ids = list(by_message)
    for start in range(0, len(message_ids), 200):
        rows = await db.execute(select(ChatAttachment.id, ChatAttachment.message_id, ChatAttachment.filename,
                                      ChatAttachment.kind, ChatAttachment.size).where(
            ChatAttachment.message_id.in_(message_ids[start:start + 200])))
        for item in rows:
            attachments[(item.message_id, item.id)] = item
    return {mid: [attachments[(mid, key)] for key in keys if (mid, key) in attachments]
            for mid, keys in by_message.items()}


async def history_payloads(db, references) -> dict[str, ChatAttachment]:
    """Resolve a batch of already selected manifests. Never follow a moved attachment."""
    owners = {item.id: item.message_id for item in references}
    keys, result = list(owners), {}
    for start in range(0, len(keys), 300):
        rows = await db.scalars(select(ChatAttachment).where(ChatAttachment.id.in_(keys[start:start + 300])))
        result.update((item.id, item) for item in rows if owners[item.id] == item.message_id)
    return result


async def bind(db, items, message):
    if not items:
        return
    for item in items:
        item.message_id = message.id
    message.metadata_ = {**(message.metadata_ or {}), "attachments": [describe(item) for item in items]}
    await db.flush()


async def read_index(db, attachment_id):
    return await db.get(AttachmentIndex, attachment_id)


async def save_index(db, attachment_id, fingerprint, chunk_count, vectors):
    # The session can be deleted while the provider builds an index.
    if await db.get(ChatAttachment, attachment_id) is None:
        return
    await db.merge(AttachmentIndex(attachment_id=attachment_id, fingerprint=fingerprint,
                                  chunk_count=chunk_count, vectors=vectors))
    await db.commit()


async def read_cached_text(db, attachment_id, key):
    row = await db.get(AttachmentReadCache, (attachment_id, key))
    return row.content if row else None


async def save_cached_text(db, attachment_id, key, content):
    if await db.get(ChatAttachment, attachment_id) is None:
        return
    await db.merge(AttachmentReadCache(attachment_id=attachment_id, cache_key=key, content=content))
    await db.commit()
