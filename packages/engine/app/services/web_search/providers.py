"""Small HTTP adapters. Search never borrows a chat model's credentials."""
import ipaddress
import json
import re
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.core.http_client import client_options
from app.models.web_search import DEEPSEEK_BASE, PUBLIC_ENDPOINTS, WebResult
from app.services.web_search import public_mcp


class SearchError(RuntimeError):
    """User-safe failure. Never include an upstream body or credential in this error."""

    def __init__(self, message: str, *, failover: bool = True, retry_after: int = 0):
        super().__init__(message)
        self.failover = failover
        self.retry_after = retry_after


@dataclass(frozen=True)
class SearchConnection:
    provider: str
    api_key: str = field(default="", repr=False)
    max_results: int = 5
    timeout_seconds: int = 20


def public_source_url(value: object) -> str | None:
    """Only clickable web sources. Never fetch the returned page automatically."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if len(value) > 4096 or "\\" in value or re.search(r"[\x00-\x1f\x7f]", value):
        return None
    try:
        parts = urlsplit(value)
        hostname = (parts.hostname or "").lower().rstrip(".")
        if (parts.scheme not in ("https", "http") or not hostname or parts.port == 0
                or parts.username is not None or parts.password is not None
                or "%" in hostname or any(char.isspace() for char in hostname)
                or hostname.endswith((".local", ".localhost", ".localdomain", ".internal", ".lan",
                                      ".intranet", ".corp", ".home.arpa"))):
            return None
        try:
            if not ipaddress.ip_address(hostname).is_global:
                return None
        except ValueError:
            # Browsers also interpret short, integer, hex and octal IPv4 forms.
            if "." not in hostname or re.fullmatch(r"(?:0x[0-9a-f]+|\d+)(?:\.(?:0x[0-9a-f]+|\d+))*", hostname):
                return None
        return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
    except ValueError:
        return None


def source_key(url: str) -> str:
    """Ignore common tracking tags for deduplication, never alter the clickable URL."""
    parts = urlsplit(url)
    query = "&".join(part for part in parts.query.split("&")
                     if not part.lower().startswith(("utm_", "gclid=", "fbclid=", "msclkid=")))
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", query, ""))


def _text(value: object) -> str:
    # Drop invalid unicode from malformed upstream JSON before persistence.
    return value.strip().encode("utf-8", "replace").decode() if isinstance(value, str) else ""


def _excerpt(item: dict, provider: str) -> str:
    if provider == "deepseek":
        # The long, query-specific summary is intended for model consumption.
        return (_text(item.get("summary")) or _text(item.get("content")) or _text(item.get("snippet")))[:10000]
    excerpts = []
    for field_name in ("highlights", "excerpts"):
        values = item.get(field_name)
        if isinstance(values, list):
            excerpts.extend(_text(value) for value in values)
    excerpts.extend(_text(item.get(key)) for key in ("content", "snippet", "description"))
    return "\n\n".join(dict.fromkeys(part for part in excerpts if part))[:10000]


def _results(data: dict, provider: str, limit: int) -> list[WebResult]:
    if provider == "firecrawl":
        content = data.get("data")
        raw_results = content.get("web") if isinstance(content, dict) else None
    else:
        raw_results = data.get("results")
    if not isinstance(raw_results, list):
        raise SearchError("搜索服务返回的内容格式异常")
    results: list[WebResult] = []
    seen: set[str] = set()
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        url = public_source_url(_text(item.get("url") or item.get("link")))
        if not url or source_key(url) in seen:
            continue
        excerpt = _excerpt(item, provider)
        # A bare title/link cannot substantiate a claim.
        if not excerpt:
            continue
        seen.add(source_key(url))
        date = _text(item.get("date")) or _text(item.get("publish_date")) or _text(item.get("published_at"))
        results.append(WebResult(
            title=(_text(item.get("title")) or urlsplit(url).hostname or url)[:500],
            url=url, excerpt=excerpt, published_at=date[:100] or None,
        ))
        if len(results) >= limit:
            break
    return results


def _request(connection: SearchConnection, query: str) -> tuple[str, dict, dict]:
    provider, count = connection.provider, connection.max_results
    headers = {"Accept": "application/json"}
    if provider in PUBLIC_ENDPOINTS:
        base = PUBLIC_ENDPOINTS[provider]
        if connection.api_key:
            raise SearchError("免密渠道不能携带密钥", failover=False)
        if provider in ("exa", "parallel"):
            headers["Accept"] = "application/json, text/event-stream"
            return base, public_mcp.request_body(provider, query, count), headers
        if provider == "firecrawl":
            return base, {"query": query, "limit": count}, headers
        headers["X-Keenable-Title"] = "AI Group"
        return base, {"query": query, "max_results": count}, headers
    if provider == "deepseek":
        if not connection.api_key:
            raise SearchError("请先配置 DeepSeek 搜索 API 密钥", failover=False)
        headers["Authorization"] = f"Bearer {connection.api_key}"
        return f"{DEEPSEEK_BASE}/tools/search", {"query": query, "count": count, "need_content": False}, headers
    raise SearchError("不支持的搜索服务", failover=False)


def _retry_after(value: str) -> int:
    if not value:
        return 0
    try:
        seconds = int(value) if value.isdigit() else int(parsedate_to_datetime(value).timestamp() - time.time()) + 1
        return max(0, min(seconds, 3600))
    except (ValueError, TypeError, OverflowError, OSError):
        return 0


def _check_response(response: httpx.Response, public: bool) -> None:
    status = response.status_code
    if status == 200:
        return
    retry = _retry_after(response.headers.get("Retry-After", ""))
    if status in (400, 413, 422):
        raise SearchError(f"搜索服务拒绝了查询（HTTP {status}），请修改检索词或参数", failover=False)
    if status in (401, 403):
        message = "此网络暂时无法使用该免密渠道" if public else "搜索服务鉴权失败，请检查密钥和服务权限"
        raise SearchError(message, retry_after=max(120, retry))
    if status == 402:
        raise SearchError("搜索服务余额不足，请检查账户额度", retry_after=max(300, retry))
    if status == 429:
        raise SearchError("搜索服务限流或额度不足，请稍后重试", retry_after=max(30, retry))
    raise SearchError(f"搜索服务暂不可用（HTTP {status}）", retry_after=retry)


async def search_web(connection: SearchConnection, query: str,
                     transport: httpx.AsyncBaseTransport | None = None) -> list[WebResult]:
    query = query.strip()
    if not query or len(query) > 500:
        raise SearchError("搜索词需为 1–500 个字符", failover=False)
    endpoint, payload, headers = _request(connection, query)
    try:
        async with httpx.AsyncClient(timeout=connection.timeout_seconds, follow_redirects=False,
                                     transport=transport, **(client_options() if transport is None else {})) as client:
            async with client.stream("POST", endpoint, json=payload, headers=headers) as response:
                _check_response(response, connection.provider in PUBLIC_ENDPOINTS)
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 2_000_000:
                        raise SearchError("搜索响应超过大小限制")
                    body.extend(chunk)
        if connection.provider in ("exa", "parallel"):
            data = public_mcp.read_results(bytes(body), connection.provider)
        else:
            data = json.loads(body)
        if not isinstance(data, dict) or data.get("error") or data.get("success") is False:
            raise SearchError("搜索服务返回错误，请检查服务配置")
        results = _results(data, connection.provider, connection.max_results)
        if len(connection.api_key) >= 8 and any(connection.api_key in item.model_dump_json() for item in results):
            raise SearchError("搜索响应中包含密钥，已丢弃这些结果")
        return results
    except httpx.TimeoutException:
        raise SearchError("搜索超时，本次没有获得可用的联网资料") from None
    except (httpx.HTTPError, httpx.InvalidURL, OSError):
        raise SearchError("无法连接搜索服务，请检查地址和网络") from None
    except (ValueError, RecursionError):
        raise SearchError("搜索服务未返回有效资料，请检查渠道或稍后重试") from None
