"""知识库列表和启用状态。"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import KnowledgeBase


async def list_knowledge_bases(db: AsyncSession) -> list[KnowledgeBase]:
    statement = select(KnowledgeBase).order_by(KnowledgeBase.created_at.desc())
    return list(await db.scalars(statement))


async def get_knowledge_base(db: AsyncSession, kb_id: str) -> KnowledgeBase | None:
    return await db.get(KnowledgeBase, kb_id)


async def create_knowledge_base(db: AsyncSession, data: dict) -> KnowledgeBase:
    kb = KnowledgeBase(**data)
    db.add(kb)
    await db.flush()
    return kb


async def toggle_knowledge_base(db: AsyncSession, kb_id: str) -> KnowledgeBase | None:
    kb = await db.get(KnowledgeBase, kb_id, with_for_update=True)
    if kb:
        kb.enabled = not kb.enabled
        await db.flush()
    return kb
