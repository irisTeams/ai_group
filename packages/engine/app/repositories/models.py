"""
仓库模块 - 模型配置 CRUD
"""
import json
from typing import Optional

from sqlalchemy import select, delete, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.models.orm import ModelProvider, ModelConfig


# ── ModelProvider ──

async def list_providers(db: AsyncSession) -> list[ModelProvider]:
    stmt = select(ModelProvider).order_by(ModelProvider.sort_order)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_provider(db: AsyncSession, provider_id: str) -> Optional[ModelProvider]:
    stmt = select(ModelProvider).where(ModelProvider.id == provider_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def create_provider(db: AsyncSession, data: dict) -> ModelProvider:
    provider = ModelProvider(**data)
    db.add(provider)
    await db.flush()
    return provider


async def update_provider(db: AsyncSession, provider_id: str, data: dict) -> Optional[ModelProvider]:
    provider = await get_provider(db, provider_id)
    if not provider:
        return None
    for k, v in data.items():
        if v is not None:
            setattr(provider, k, v)
    await db.flush()
    return provider


async def delete_provider(db: AsyncSession, provider_id: str) -> bool:
    stmt = delete(ModelProvider).where(ModelProvider.id == provider_id)
    result = await db.execute(stmt)
    await db.flush()
    return result.rowcount > 0


# ── ModelConfig ──

async def list_model_configs(db: AsyncSession) -> list[ModelConfig]:
    stmt = select(ModelConfig).where(ModelConfig.modality == "text").order_by(ModelConfig.sort_order)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_participant_configs(db: AsyncSession, ids: list[str]) -> dict[str, ModelConfig]:
    """Resolve an entire discussion and its providers in one query."""
    statement = select(ModelConfig).options(joinedload(ModelConfig.provider)).where(
        ModelConfig.id.in_(ids), ModelConfig.modality == "text")
    return {model.id: model for model in await db.scalars(statement)}


async def get_model_config(db: AsyncSession, model_id: str, *, for_update: bool = False) -> Optional[ModelConfig]:
    stmt = (
        select(ModelConfig)
        .options(joinedload(ModelConfig.provider))
        .where(ModelConfig.id == model_id, ModelConfig.modality == "text")
    )
    if for_update:
        stmt = stmt.with_for_update()
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def create_model_config(db: AsyncSession, data: dict) -> ModelConfig:
    model = ModelConfig(**data)
    db.add(model)
    await db.flush()
    return model


async def update_model_config(db: AsyncSession, model_id: str, data: dict) -> Optional[ModelConfig]:
    model = await db.get(ModelConfig, model_id)
    if not model or model.modality != "text":
        return None
    for k, v in data.items():
        if v is not None:
            setattr(model, k, v)
    await db.flush()
    return model


async def delete_model_config(db: AsyncSession, model_id: str) -> bool:
    stmt = delete(ModelConfig).where(ModelConfig.id == model_id, ModelConfig.modality == "text")
    result = await db.execute(stmt)
    await db.flush()
    return result.rowcount > 0


async def unset_all_chief_judges(db: AsyncSession):
    """将所有模型的 is_chief_judge 置为 False"""
    stmt = select(ModelConfig).where(ModelConfig.is_chief_judge == True, ModelConfig.modality == "text")
    result = await db.execute(stmt)
    for model in result.scalars().all():
        model.is_chief_judge = False
    await db.flush()


async def set_chief_judge(db: AsyncSession, model_id: str) -> Optional[ModelConfig]:
    """设置指定模型为主审官"""
    await unset_all_chief_judges(db)
    model = await get_model_config(db, model_id)
    if model:
        model.is_chief_judge = True
        await db.flush()
    return model


async def get_chief_judge(db: AsyncSession) -> Optional[ModelConfig]:
    stmt = select(ModelConfig).where(ModelConfig.is_chief_judge == True, ModelConfig.modality == "text")
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


# ── EmbeddingConfig ──

from app.models.orm import EmbeddingConfig


async def list_embedding_configs(db: AsyncSession) -> list[EmbeddingConfig]:
    stmt = select(EmbeddingConfig).order_by(EmbeddingConfig.sort_order)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_embedding_config(db: AsyncSession, config_id: str) -> Optional[EmbeddingConfig]:
    stmt = select(EmbeddingConfig).where(EmbeddingConfig.id == config_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def create_embedding_config(db: AsyncSession, data: dict) -> EmbeddingConfig:
    config = EmbeddingConfig(**data)
    db.add(config)
    await db.flush()
    return config


async def update_embedding_config(db: AsyncSession, config_id: str, data: dict) -> Optional[EmbeddingConfig]:
    config = await get_embedding_config(db, config_id)
    if not config:
        return None
    for k, v in data.items():
        if v is not None:
            setattr(config, k, v)
    await db.flush()
    return config


async def delete_embedding_config(db: AsyncSession, config_id: str) -> bool:
    stmt = delete(EmbeddingConfig).where(EmbeddingConfig.id == config_id)
    result = await db.execute(stmt)
    await db.flush()
    return result.rowcount > 0


async def get_default_embedding_config(db: AsyncSession) -> Optional[EmbeddingConfig]:
    stmt = select(EmbeddingConfig).where(
        EmbeddingConfig.is_default == True,
        EmbeddingConfig.enabled == True,
    )
    result = await db.execute(stmt)
    config = result.scalar_one_or_none()
    if not config:
        stmt2 = select(EmbeddingConfig).where(EmbeddingConfig.enabled == True).order_by(EmbeddingConfig.sort_order)
        result2 = await db.execute(stmt2)
        config = result2.scalars().first()
    return config


async def set_default_embedding_config(db: AsyncSession, config_id: str) -> Optional[EmbeddingConfig]:
    stmt = select(EmbeddingConfig).where(EmbeddingConfig.is_default == True)
    result = await db.execute(stmt)
    for c in result.scalars().all():
        c.is_default = False
    config = await get_embedding_config(db, config_id)
    if config:
        config.is_default = True
        config.enabled = True
        await db.flush()
    return config


# ── RerankConfig ──

from app.models.orm import RerankConfig


async def list_rerank_configs(db: AsyncSession) -> list[RerankConfig]:
    stmt = select(RerankConfig).order_by(RerankConfig.sort_order)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_rerank_config(db: AsyncSession, config_id: str) -> Optional[RerankConfig]:
    stmt = select(RerankConfig).where(RerankConfig.id == config_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def create_rerank_config(db: AsyncSession, data: dict) -> RerankConfig:
    config = RerankConfig(**data)
    db.add(config)
    await db.flush()
    return config


async def update_rerank_config(db: AsyncSession, config_id: str, data: dict) -> Optional[RerankConfig]:
    config = await get_rerank_config(db, config_id)
    if not config:
        return None
    for k, v in data.items():
        if v is not None:
            setattr(config, k, v)
    await db.flush()
    return config


async def delete_rerank_config(db: AsyncSession, config_id: str) -> bool:
    stmt = delete(RerankConfig).where(RerankConfig.id == config_id)
    result = await db.execute(stmt)
    await db.flush()
    return result.rowcount > 0


async def get_default_rerank_config(db: AsyncSession) -> Optional[RerankConfig]:
    stmt = select(RerankConfig).where(
        RerankConfig.is_default == True,
        RerankConfig.enabled == True,
    )
    result = await db.execute(stmt)
    config = result.scalar_one_or_none()
    if not config:
        stmt2 = select(RerankConfig).where(RerankConfig.enabled == True).order_by(RerankConfig.sort_order)
        result2 = await db.execute(stmt2)
        config = result2.scalars().first()
    return config


async def set_default_rerank_config(db: AsyncSession, config_id: str) -> Optional[RerankConfig]:
    stmt = select(RerankConfig).where(RerankConfig.is_default == True)
    result = await db.execute(stmt)
    for c in result.scalars().all():
        c.is_default = False
    config = await get_rerank_config(db, config_id)
    if config:
        config.is_default = True
        config.enabled = True
        await db.flush()
    return config
