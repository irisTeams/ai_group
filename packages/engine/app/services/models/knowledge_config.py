"""Validate custom retrieval endpoints without exposing or silently relocating saved keys."""
from fastapi import HTTPException

from app.services.models.connections import normalize_api_base


def validate_knowledge_config(data, current=None, *, embedding=False):
    values = {key: value for key, value in data.items() if value is not None}
    if current and not (values.get("api_key") or "").strip():
        values.pop("api_key", None)
    def value(key, default=""):
        result = values.get(key, getattr(current, key, default))
        return result.strip() if isinstance(result, str) else result
    if value("provider", "openai") not in ("openai", "openai-api", "openai-compatible"):
        raise HTTPException(400, "请使用自定义 OpenAI 兼容接口")
    for key, maximum in (("name", 100), ("model_name", 200)):
        result = value(key)
        if not result or len(result) > maximum:
            raise HTTPException(400, "请填写有效的配置名称和模型 ID")
        if key in values:
            values[key] = result
    endpoint = normalize_api_base(value("api_base"))
    if endpoint.endswith(("/embeddings", "/rerank")):
        raise HTTPException(400, "请填写基础地址，不要包含 /embeddings 或 /rerank")
    if "api_base" in values:
        values["api_base"] = endpoint
    if current and endpoint != current.api_base.rstrip("/") and not (values.get("api_key") or "").strip():
        raise HTTPException(400, "接口地址已变化，请重新填写该地址对应的 API 密钥")
    if not value("api_key"):
        raise HTTPException(400, "请填写 API 密钥；编辑时留空以保留原密钥")
    if "api_key" in values:
        values["api_key"] = value("api_key")
    if embedding and not 1 <= value("dimension", 1536) <= 8192:
        raise HTTPException(400, "向量维度必须在 1–8192 之间，且与模型实际输出一致")
    return values
