"""
向量模型配置 API 路由
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.repositories.models import (
    list_embedding_configs, get_embedding_config,
    create_embedding_config, update_embedding_config,
    delete_embedding_config, set_default_embedding_config,
)
from app.models.model_config import EmbeddingConfigCreate, EmbeddingConfigUpdate
from app.services.models.knowledge_config import validate_knowledge_config

router = APIRouter(prefix="/api/embedding", tags=["embedding"])


@router.get("/configs")
async def api_list_embedding_configs(db: AsyncSession = Depends(get_db)):
    configs = await list_embedding_configs(db)
    return {"items": [{
        "id": c.id, "name": c.name, "icon": c.icon,
        "color": c.color, "description": c.description,
        "provider": c.provider, "model_name": c.model_name,
        "api_base": c.api_base, "dimension": c.dimension,
        "enabled": c.enabled, "is_default": c.is_default,
        "has_api_key": bool(c.api_key),
        "sort_order": c.sort_order,
        "created_at": c.created_at.isoformat(),
    } for c in configs], "total": len(configs)}


@router.post("/configs", status_code=201)
async def api_create_embedding_config(data: EmbeddingConfigCreate,
                                       db: AsyncSession = Depends(get_db)):
    config = await create_embedding_config(db, validate_knowledge_config(data.model_dump(), embedding=True))
    return {"id": config.id, "message": "向量模型创建成功"}


@router.put("/configs/{config_id}")
async def api_update_embedding_config(config_id: str, data: EmbeddingConfigUpdate,
                                       db: AsyncSession = Depends(get_db)):
    current = await get_embedding_config(db, config_id)
    if not current:
        raise HTTPException(status_code=404, detail="向量模型不存在")
    config = await update_embedding_config(db, config_id,
        validate_knowledge_config(data.model_dump(exclude_unset=True), current, embedding=True))
    if not config:
        raise HTTPException(status_code=404, detail="向量模型不存在")
    return {"id": config.id, "message": "更新成功"}


@router.delete("/configs/{config_id}")
async def api_delete_embedding_config(config_id: str, db: AsyncSession = Depends(get_db)):
    ok = await delete_embedding_config(db, config_id)
    if not ok:
        raise HTTPException(status_code=404, detail="向量模型不存在")
    return {"message": "删除成功"}


@router.post("/configs/{config_id}/toggle")
async def api_toggle_embedding_config(config_id: str, db: AsyncSession = Depends(get_db)):
    config = await get_embedding_config(db, config_id)
    if not config:
        raise HTTPException(status_code=404, detail="向量模型不存在")
    if not config.enabled:
        validate_knowledge_config({}, config, embedding=True)
    config.enabled = not config.enabled
    await db.flush()
    return {"id": config.id, "enabled": config.enabled}


@router.post("/configs/{config_id}/set-default")
async def api_set_default_embedding(config_id: str, db: AsyncSession = Depends(get_db)):
    current = await get_embedding_config(db, config_id)
    if not current:
        raise HTTPException(status_code=404, detail="向量模型不存在")
    validate_knowledge_config({}, current, embedding=True)
    config = await set_default_embedding_config(db, config_id)
    if not config:
        raise HTTPException(status_code=404, detail="向量模型不存在")
    return {"id": config.id, "message": "已设为默认向量模型"}
