"""
重排模型配置 API 路由
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.repositories.models import (
    list_rerank_configs, get_rerank_config,
    create_rerank_config, update_rerank_config,
    delete_rerank_config, set_default_rerank_config,
)
from app.models.model_config import RerankConfigCreate, RerankConfigUpdate
from app.services.models.knowledge_config import validate_knowledge_config

router = APIRouter(prefix="/api/rerank", tags=["rerank"])


@router.get("/configs")
async def api_list_rerank_configs(db: AsyncSession = Depends(get_db)):
    configs = await list_rerank_configs(db)
    return {"items": [{
        "id": c.id, "name": c.name, "icon": c.icon,
        "color": c.color, "description": c.description,
        "provider": c.provider, "model_name": c.model_name,
        "api_base": c.api_base, "enabled": c.enabled,
        "is_default": c.is_default, "sort_order": c.sort_order,
        "has_api_key": bool(c.api_key),
        "created_at": c.created_at.isoformat(),
    } for c in configs], "total": len(configs)}


@router.post("/configs", status_code=201)
async def api_create_rerank_config(data: RerankConfigCreate,
                                    db: AsyncSession = Depends(get_db)):
    config = await create_rerank_config(db, validate_knowledge_config(data.model_dump()))
    return {"id": config.id, "message": "重排模型创建成功"}


@router.put("/configs/{config_id}")
async def api_update_rerank_config(config_id: str, data: RerankConfigUpdate,
                                    db: AsyncSession = Depends(get_db)):
    current = await get_rerank_config(db, config_id)
    if not current:
        raise HTTPException(status_code=404, detail="重排模型不存在")
    config = await update_rerank_config(db, config_id,
        validate_knowledge_config(data.model_dump(exclude_unset=True), current))
    if not config:
        raise HTTPException(status_code=404, detail="重排模型不存在")
    return {"id": config.id, "message": "更新成功"}


@router.delete("/configs/{config_id}")
async def api_delete_rerank_config(config_id: str, db: AsyncSession = Depends(get_db)):
    ok = await delete_rerank_config(db, config_id)
    if not ok:
        raise HTTPException(status_code=404, detail="重排模型不存在")
    return {"message": "删除成功"}


@router.post("/configs/{config_id}/toggle")
async def api_toggle_rerank_config(config_id: str, db: AsyncSession = Depends(get_db)):
    config = await get_rerank_config(db, config_id)
    if not config:
        raise HTTPException(status_code=404, detail="重排模型不存在")
    if not config.enabled:
        validate_knowledge_config({}, config)
    config.enabled = not config.enabled
    await db.flush()
    return {"id": config.id, "enabled": config.enabled}


@router.post("/configs/{config_id}/set-default")
async def api_set_default_rerank(config_id: str, db: AsyncSession = Depends(get_db)):
    current = await get_rerank_config(db, config_id)
    if not current:
        raise HTTPException(status_code=404, detail="重排模型不存在")
    validate_knowledge_config({}, current)
    config = await set_default_rerank_config(db, config_id)
    if not config:
        raise HTTPException(status_code=404, detail="重排模型不存在")
    return {"id": config.id, "message": "已设为默认重排模型"}
