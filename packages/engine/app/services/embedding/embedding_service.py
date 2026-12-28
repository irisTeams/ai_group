"""Encode and validate document and query vectors."""
import hashlib
import json
import math

import httpx
from app.core.http_client import client_options


class EmbeddingError(ValueError):
    pass


def validate_vectors(data, count, dimension):
    if not isinstance(data, list) or len(data) != count:
        raise EmbeddingError("向量服务返回条数不匹配")
    for vector in data:
        if not isinstance(vector, list) or len(vector) != dimension:
            raise EmbeddingError("向量维度与配置不匹配")
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) for value in vector):
            raise EmbeddingError("向量包含无效数值")
        if not any(value != 0 for value in vector):
            raise EmbeddingError("向量服务返回全零向量")
    return data


class OpenAIEmbedding:
    def __init__(self, api_base, api_key, model_name, dimension=1536):
        self.api_base, self.api_key = api_base.rstrip("/"), api_key
        self.model_name, self.dimension = model_name, dimension

    async def encode(self, texts):
        try:
            async with httpx.AsyncClient(timeout=45, follow_redirects=False, **client_options()) as client:
                async with client.stream("POST", f"{self.api_base}/embeddings",
                        headers={"Authorization": f"Bearer {self.api_key}"},
                        json={"model": self.model_name, "input": texts}) as response:
                    if response.status_code != 200:
                        raise EmbeddingError(f"向量服务请求失败（HTTP {response.status_code}）")
                    body = bytearray()
                    async for part in response.aiter_bytes():
                        body.extend(part)
                        if len(body) > 8 * 1024 * 1024:
                            raise EmbeddingError("向量服务响应过大")
            items = json.loads(body)["data"]
            if sorted(item["index"] for item in items) != list(range(len(texts))):
                raise EmbeddingError("向量服务返回索引不匹配")
            return validate_vectors([item["embedding"] for item in sorted(items, key=lambda x: x["index"])],
                                    len(texts), self.dimension)
        except EmbeddingError:
            raise
        except httpx.TimeoutException:
            raise EmbeddingError("向量服务超时，可重试索引") from None
        except Exception:
            raise EmbeddingError("向量服务连接失败或返回无效数据") from None


def get_embedding_model(provider="openai", model_name="text-embedding-3-small", api_base="", api_key="", dimension=1536):
    if provider not in ("openai", "openai-api", "openai-compatible"):
        raise EmbeddingError("此向量服务尚未接入；可使用关键词检索")
    if not api_base or not api_key or not 1 <= dimension <= 8192:
        raise EmbeddingError("向量连接或维度配置不完整")
    # Request-scoped clients avoid stale credentials and event-loop-bound cached HTTP clients.
    return OpenAIEmbedding(api_base, api_key, model_name, dimension)


def embedding_identity(config):
    values = {"provider": config.provider, "model": config.model_name,
              "api_base": config.api_base.rstrip("/"), "dimension": config.dimension}
    return {**values, "fingerprint": hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()}


async def encode_texts(texts, provider="openai", model_name="text-embedding-3-small", api_base="", api_key="", dimension=1536):
    return await get_embedding_model(provider, model_name, api_base, api_key, dimension).encode(texts)


async def encode_query(text, provider="openai", model_name="text-embedding-3-small", api_base="", api_key="", dimension=1536):
    return (await encode_texts([text], provider, model_name, api_base, api_key, dimension))[0]
