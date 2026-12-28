"""Connection identity, model discovery and configuration."""
import asyncio
import json
from collections.abc import Sequence
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.http_client import client_options
from app.models.model_config import ConnectionModel, ModelConnectionCreate, ModelConnectionsCreate
from app.services.discussion.context import catalog_window, effective_window
from app.repositories.models import (
    create_model_config, create_provider, get_provider, list_providers, list_model_configs,
)


def is_local_provider(name: str) -> bool:
    return "ollama" in name.casefold()


def connection_issue(model) -> str | None:
    if not model.model_name.strip():
        return "请填写模型 ID"
    if not model_endpoint(model.provider, model.api_base):
        return "请填写模型的 API 地址"
    if not is_local_provider(model.provider.name) and not model.api_key.strip():
        return "请填写模型的 API 密钥"
    return None


def model_runnable(model) -> bool:
    return model.enabled and connection_issue(model) is None


def model_endpoint(provider, override: str) -> str:
    if not provider:
        return ""
    endpoint = override.strip() or provider.api_base.strip()
    if endpoint:
        endpoint = endpoint.rstrip("/")
        return "" if _api_base_issue(endpoint) else endpoint
    if is_local_provider(provider.name):
        return "http://localhost:11434/v1"
    if provider.name.strip().casefold() == "anthropic":
        return "https://api.anthropic.com/v1"
    if provider.name.strip().casefold() == "openai":
        return "https://api.openai.com/v1"
    return ""


def _api_base_issue(value: str) -> str | None:
    try:
        parts = urlsplit(value)
        valid = parts.scheme in ("http", "https") and parts.hostname and parts.port != 0
    except ValueError:
        valid = False
    if not valid or parts.username is not None or "?" in value or "#" in value:
        return "请填写完整的 HTTP(S) API 基础地址，不要包含密钥、参数或账号密码"
    if not value.isprintable() or any(char.isspace() for char in value) or "\\" in value:
        return "API 地址不能包含空格或反斜杠"
    if parts.path.endswith(("/chat/completions", "/models", "/responses")):
        return "请填写 API 基础地址，不要包含 /chat/completions、/responses 或 /models"
    return None


def normalize_api_base(value: str) -> str:
    value = value.strip().rstrip("/")
    if issue := _api_base_issue(value):
        raise HTTPException(400, issue)
    return value


async def _add_models(
    db: AsyncSession,
    data: ModelConnectionCreate | ModelConnectionsCreate,
    models: Sequence[ConnectionModel | ModelConnectionCreate],
    *,
    skip_existing: bool,
):
    """Resolve the provider and credentials once for the whole selection."""
    api_base = normalize_api_base(data.api_base)
    provider = await get_provider(db, data.provider_id) if data.provider_id else None
    if data.provider_id and not provider:
        raise HTTPException(400, "服务商不存在，请重新选择")
    provider_name = provider.name if provider else data.provider_name
    local = is_local_provider(provider_name)
    if not local and not data.api_key:
        raise HTTPException(400, "远程模型必须配置 API 密钥")

    providers = await list_providers(db) if skip_existing or not provider else []
    skipped = []
    if skip_existing:
        by_id = {p.id: p for p in providers}
        existing = {
            item.model_name: item.id for item in await list_model_configs(db)
            if model_endpoint(by_id.get(item.provider_id), item.api_base) == api_base
        }
        skipped = [existing[item.model_name] for item in models if item.model_name in existing]
        models = [item for item in models if item.model_name not in existing]
        if not models:
            return [], skipped

    if not provider:
        provider = next((p for p in providers if p.name.casefold() == provider_name.casefold()
                         and model_endpoint(p, "") == api_base), None)
    if not provider:
        provider = await create_provider(db, {
            "name": provider_name, "api_base": api_base, "icon": "model", "color": "#555555",
        })
    created = []
    for item in models:
        created.append(await create_model_config(db, {
            "name": item.name, "provider_id": provider.id, "model_name": item.model_name,
            "api_base": api_base, "api_key": "" if local else data.api_key, "icon": "model",
            "color": provider.color, "context_window": effective_window(item.model_name, item.context_window, provider_name),
            "accepts_image": item.accepts_image,
        }))
    return created, skipped


async def create_connection(db: AsyncSession, data: ModelConnectionCreate):
    created, _ = await _add_models(db, data, [data], skip_existing=False)
    return created[0]


async def create_connections(db: AsyncSession, data: ModelConnectionsCreate):
    """One transaction for the entire selection; retries skip existing endpoint/model pairs."""
    if len({item.model_name for item in data.models}) != len(data.models):
        raise HTTPException(400, "所选模型 ID 重复")
    created, skipped = await _add_models(db, data, data.models, skip_existing=True)
    return {"ids": [model.id for model in created], "skipped_ids": skipped}


async def discover_models(api_base: str, api_key: str) -> list[dict]:
    url = normalize_api_base(api_base) + "/models"
    headers = {"Accept": "application/json"}
    if urlsplit(url).hostname == "api.anthropic.com":
        headers["anthropic-version"] = "2023-06-01"
        if api_key:
            headers["x-api-key"] = api_key
        url += "?limit=1000"
    elif api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    # Requests stay on the configured endpoint, including local servers.
    try:
        async with asyncio.timeout(12), httpx.AsyncClient(timeout=10, follow_redirects=False, **client_options()) as client:
            async with client.stream("GET", url, headers=headers) as response:
                if response.status_code in (401, 403):
                    raise HTTPException(400, "密钥无效或没有访问权限，请检查当前服务商的 API 密钥")
                if response.status_code == 404:
                    raise HTTPException(400, "该地址未提供模型列表，请检查基础地址或直接填写模型 ID")
                if response.status_code == 429:
                    raise HTTPException(429, "服务商请求频率受限，请稍后重试或手动填写模型 ID")
                if not response.is_success:
                    raise HTTPException(502, "服务商暂时无法返回模型列表，可直接填写模型 ID")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > 4 * 1024 * 1024:
                        raise HTTPException(502, "模型列表过大，请手动填写模型 ID")
        payload = json.loads(body)
    except (httpx.TimeoutException, TimeoutError):
        raise HTTPException(504, "读取模型列表超时，请检查连接或手动填写模型 ID") from None
    except (httpx.HTTPError, ValueError):
        # Upstream errors can echo Authorization headers. Do not return or log their body.
        raise HTTPException(502, "无法读取模型列表，请检查地址与连接，或手动填写模型 ID") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise HTTPException(502, "服务商返回的列表格式不兼容，请手动填写模型 ID")
    models = {}
    for item in payload["data"][:5000]:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 200:
            continue
        architecture = item.get("architecture")
        architecture = architecture if isinstance(architecture, dict) else {}
        outputs = item.get("output_modalities", architecture.get("output_modalities"))
        if isinstance(outputs, list) and outputs and "text" not in outputs:
            continue
        inputs = item.get("input_modalities", architecture.get("input_modalities"))
        declared = item.get("capabilities")
        declared = declared if isinstance(declared, dict) else {}
        accepts_image = "image" in inputs if isinstance(inputs, list) and inputs else None
        if accepts_image is None and type(declared.get("vision")) is bool:
            accepts_image = declared["vision"]
        label = item.get("name") or item.get("display_name") or model_id
        models[model_id] = {
            "id": model_id, "name": str(label)[:100],
            "context_window": catalog_window(item),
            "accepts_image": accepts_image,
        }
    return sorted(models.values(), key=lambda item: item["id"].casefold())
