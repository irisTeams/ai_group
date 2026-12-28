"""Bounded asynchronous OpenAI-compatible /rerank requests, without synthetic scores."""
import asyncio
import json
import math

import httpx
from app.core.http_client import client_options


class RerankError(ValueError):
    pass


async def rerank_documents(query, documents, *, provider, model_name, api_base, api_key):
    if provider not in ("openai", "openai-api", "openai-compatible") or not api_base or not api_key:
        raise RerankError("重排连接尚未配置完整")
    try:
        async with asyncio.timeout(20), httpx.AsyncClient(timeout=18, follow_redirects=False, **client_options()) as client:
            async with client.stream("POST", api_base.rstrip("/") + "/rerank",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"model": model_name, "query": query, "documents": documents,
                          "top_n": len(documents), "return_documents": False}) as response:
                if response.status_code != 200:
                    raise RerankError(f"重排服务请求失败（HTTP {response.status_code}）")
                body = bytearray()
                async for part in response.aiter_bytes():
                    body.extend(part)
                    if len(body) > 2 * 1024 * 1024:
                        raise RerankError("重排服务响应过大")
        results = json.loads(body)["results"]
        if not isinstance(results, list) or len(results) != len(documents):
            raise ValueError("count")
        scores = {}
        for result in results:
            index, score = result["index"], result["relevance_score"]
            if (type(index) is not int or not 0 <= index < len(documents) or index in scores
                    or type(score) not in (float, int) or not math.isfinite(score)):
                raise ValueError("score")
            scores[index] = score
        return scores
    except RerankError:
        raise
    except (httpx.TimeoutException, TimeoutError):
        raise RerankError("重排服务超时") from None
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise RerankError("重排服务连接失败或返回无效数据") from None
