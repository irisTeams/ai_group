"""Manage chat providers, model connections and the default synthesis model."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.repositories.models import (
    list_providers, get_provider, create_provider, delete_provider,
    list_model_configs, get_model_config, create_model_config,
    update_model_config, delete_model_config, set_chief_judge, get_chief_judge,
)
from app.models.model_config import (
    ProviderCreate,
    ModelConfigCreate, ModelConfigUpdate,
    ChiefJudgeSetRequest, ModelCatalogRequest, ModelConnectionCreate, ModelConnectionsCreate,
)
from app.services.models.connections import (
    connection_issue, create_connection, create_connections, discover_models, is_local_provider,
    model_endpoint, normalize_api_base,
)
from app.services.discussion.context import effective_window

router = APIRouter(prefix="/api/models", tags=["model_configs"])


@router.get("/providers")
async def api_list_providers(db: AsyncSession = Depends(get_db)):
    providers = await list_providers(db)
    return {"items": [{"id": p.id, "name": p.name, "icon": p.icon, "color": p.color,
                       "api_base": p.api_base, "description": p.description,
                       "sort_order": p.sort_order} for p in providers],
            "total": len(providers)}


@router.post("/providers", status_code=201)
async def api_create_provider(data: ProviderCreate, db: AsyncSession = Depends(get_db)):
    payload = data.model_dump()
    if data.api_base:
        payload["api_base"] = normalize_api_base(data.api_base)
    provider = await create_provider(db, payload)
    return {"id": provider.id, "message": "服务商创建成功"}


@router.delete("/providers/{provider_id}")
async def api_delete_provider(provider_id: str, db: AsyncSession = Depends(get_db)):
    ok = await delete_provider(db, provider_id)
    if not ok:
        raise HTTPException(status_code=404, detail="服务商不存在")
    return {"message": "删除成功"}


@router.post("/catalog")
async def api_model_catalog(data: ModelCatalogRequest):
    items = await discover_models(data.api_base, data.api_key)
    return {"items": items, "total": len(items)}


@router.post("/connections", status_code=201)
async def api_create_connection(data: ModelConnectionCreate, db: AsyncSession = Depends(get_db)):
    model = await create_connection(db, data)
    return {"id": model.id, "message": "模型已添加"}


@router.post("/connections/batch", status_code=201)
async def api_create_connections(data: ModelConnectionsCreate, db: AsyncSession = Depends(get_db)):
    return await create_connections(db, data)


@router.get("/configs")
async def api_list_model_configs(db: AsyncSession = Depends(get_db)):
    models = await list_model_configs(db)
    return {"items": [{
        "id": m.id, "name": m.name, "icon": m.icon, "color": m.color,
        "description": m.description, "provider_id": m.provider_id,
        "model_name": m.model_name, "api_base": m.api_base,
        "is_chief_judge": m.is_chief_judge, "enabled": m.enabled,
        "has_api_key": bool((m.api_key or "").strip()),
        "context_window": m.context_window,
        "accepts_image": m.accepts_image,
        "sort_order": m.sort_order,
    } for m in models], "total": len(models)}


@router.post("/configs", status_code=201)
async def api_create_model_config(data: ModelConfigCreate, db: AsyncSession = Depends(get_db)):
    provider = await get_provider(db, data.provider_id)
    if not provider:
        raise HTTPException(status_code=400, detail="服务商不存在")
    payload = data.model_dump()
    if is_local_provider(provider.name):
        payload["api_key"] = ""
    elif not data.api_key:
        raise HTTPException(status_code=400, detail="远程模型必须配置 API 密钥")
    if data.api_base:
        payload["api_base"] = normalize_api_base(data.api_base)
    elif not model_endpoint(provider, ""):
        raise HTTPException(400, "请填写模型的 API 地址")
    payload["context_window"] = effective_window(payload["model_name"], data.context_window, provider.name)
    model = await create_model_config(db, payload)
    return {"id": model.id, "message": "模型配置创建成功"}


@router.put("/configs/{model_id}")
async def api_update_model_config(model_id: str, data: ModelConfigUpdate,
                                  db: AsyncSession = Depends(get_db)):
    current = await get_model_config(db, model_id, for_update=True)
    if not current:
        raise HTTPException(status_code=404, detail="模型不存在")
    payload = data.model_dump(exclude_unset=True, exclude_none=True)
    provider_changed = data.provider_id is not None and data.provider_id != current.provider_id
    target = await get_provider(db, data.provider_id) if provider_changed else current.provider
    if not target:
        raise HTTPException(400, "服务商不存在")
    provider_name = target.name
    if data.api_base:
        payload["api_base"] = normalize_api_base(data.api_base)
    elif provider_changed:
        payload["api_base"] = ""
    endpoint = model_endpoint(target, payload.get("api_base", current.api_base))
    if not endpoint:
        raise HTTPException(400, "请填写模型的 API 地址")
    connection_changed = provider_changed or endpoint != model_endpoint(current.provider, current.api_base)
    if is_local_provider(provider_name):
        if current.api_key or data.api_key:
            payload["api_key"] = ""
    elif not data.api_key:
        if connection_changed:
            raise HTTPException(400, "连接地址或服务商已更改，请填写对应的 API 密钥")
        if not current.api_key.strip():
            raise HTTPException(400, "请填写 API 密钥")
        payload.pop("api_key", None)

    model_name = payload.get("model_name", current.model_name)
    if not model_name.strip():
        raise HTTPException(400, "请填写模型 ID")
    if data.enabled is False:
        payload["is_chief_judge"] = False
    changed = connection_changed or model_name != current.model_name
    if changed:
        payload.setdefault("accepts_image", False)
    if (changed or "context_window" in data.model_fields_set) and data.context_window is None:
        payload["context_window"] = effective_window(model_name, None, provider_name)
    model = await update_model_config(db, model_id, payload)
    return {"id": model.id, "message": "更新成功"}


@router.delete("/configs/{model_id}")
async def api_delete_model_config(model_id: str, db: AsyncSession = Depends(get_db)):
    ok = await delete_model_config(db, model_id)
    if not ok:
        raise HTTPException(status_code=404, detail="模型不存在")
    return {"message": "删除成功"}


@router.post("/configs/{model_id}/toggle")
async def api_toggle_model(model_id: str, db: AsyncSession = Depends(get_db)):
    model = await get_model_config(db, model_id, for_update=True)
    if not model:
        raise HTTPException(status_code=404, detail="模型不存在")
    next_enabled = not model.enabled
    if next_enabled and (issue := connection_issue(model)):
        raise HTTPException(400, issue)
    model.enabled = next_enabled
    if not model.enabled and model.is_chief_judge:
        model.is_chief_judge = False
    await db.flush()
    return {"id": model.id, "enabled": model.enabled}


@router.post("/chief-judge")
async def api_set_chief_judge(data: ChiefJudgeSetRequest, db: AsyncSession = Depends(get_db)):
    current = await get_model_config(db, data.model_id)
    if not current:
        raise HTTPException(status_code=404, detail="模型不存在")
    if not current.enabled:
        raise HTTPException(status_code=400, detail="请先启用模型再设为汇总模型")
    if issue := connection_issue(current):
        raise HTTPException(400, issue)

    model = await set_chief_judge(db, data.model_id)
    if not model:
        raise HTTPException(status_code=404, detail="模型不存在")
    return {"id": model.id, "name": model.name, "message": "汇总模型设置成功"}


@router.get("/chief-judge")
async def api_get_chief_judge(db: AsyncSession = Depends(get_db)):
    chief = await get_chief_judge(db)
    if not chief:
        return {"id": None, "name": None}
    return {"id": chief.id, "name": chief.name, "icon": chief.icon, "color": chief.color}
