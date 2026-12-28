"""Read old search limits, but never route queries using persisted vendor URLs."""
from dataclasses import dataclass, field
import hmac
import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.research import SearchConfig
from app.models.web_search import DEEPSEEK_BASE, PUBLIC_ENDPOINTS, SearchSettingsInput, SearchSettingsPublic
from app.services.web_search.providers import SearchConnection


# Process-local validators expire on restart. A raw key, reusable key hash or
# timestamp must not be exposed to other clients or written to browser caches.
_VALIDATOR_SECRET = secrets.token_bytes(32)
_DEEPSEEK_ID = "deepseek"
_SLOTS = ("default", _DEEPSEEK_ID, *(f"web:{i:02d}" for i in range(12)))


@dataclass(frozen=True)
class SearchProfile:
    max_queries_per_model: int
    channels: tuple[SearchConnection, ...] = field(repr=False)


async def search_rows(db: AsyncSession, *, lock: bool = False) -> list[SearchConfig]:
    stmt = select(SearchConfig).where(SearchConfig.id.in_(_SLOTS)).order_by(SearchConfig.id)
    if lock:
        stmt = stmt.with_for_update()
    return list((await db.scalars(stmt)).all())


def _deepseek(rows: list[SearchConfig]) -> SearchConfig | None:
    dedicated = next((row for row in rows if row.id == _DEEPSEEK_ID), None)
    # Do not repurpose a secret from any custom endpoint or chat provider.
    return next((row for row in ([dedicated] if dedicated else rows)
                 if row.provider == "deepseek" and row.api_base.rstrip("/") == DEEPSEEK_BASE), None)


def _limits(rows: list[SearchConfig]) -> tuple[int, int, int]:
    if not rows:
        return 2, 5, 20
    row = next((row for row in rows if row.id == "default"), rows[0])
    queries = row.max_queries_per_model if 1 <= row.max_queries_per_model <= 4 else 2
    results = row.max_results if 1 <= row.max_results <= 10 else 5
    timeout = row.timeout_seconds if 5 <= row.timeout_seconds <= 60 else 20
    return queries, results, timeout


def _valid_key(key: str) -> bool:
    return bool(key and len(key) <= 512 and key.isascii() and key.isprintable() and " " not in key)


def public_search_settings(rows: list[SearchConfig]) -> SearchSettingsPublic:
    saved = _deepseek(rows)
    # Older versions used default.enabled as the global switch. Even a selected
    # fallback remained paused when the global switch was off. Preserve that
    # choice for paid calls without disabling the built-in anonymous pool.
    active = bool(saved and saved.enabled and (
        saved.id == _DEEPSEEK_ID or any(row.id == "default" and row.enabled for row in rows)))
    has_key = bool(saved and _valid_key(saved.api_key or ""))
    return SearchSettingsPublic(deepseek_enabled=active and has_key, has_api_key=has_key)


def settings_etag(rows: list[SearchConfig]) -> str:
    saved = _deepseek(rows)
    enabled = public_search_settings(rows).deepseek_enabled
    value = bytes([enabled]) + (saved.api_key or "").encode("utf-8") if saved else b""
    return '"' + hmac.digest(_VALIDATOR_SECRET, value, "sha256").hex() + '"'


def search_profile(rows: list[SearchConfig]) -> SearchProfile:
    queries, results, timeout = _limits(rows)
    channels = [SearchConnection(provider, max_results=results, timeout_seconds=timeout)
                for provider in PUBLIC_ENDPOINTS]
    saved = _deepseek(rows)
    if saved and public_search_settings(rows).deepseek_enabled:
        channels.append(SearchConnection("deepseek", saved.api_key, results, timeout))
    return SearchProfile(queries, tuple(channels))


async def get_search_settings(db: AsyncSession) -> SearchProfile:
    return search_profile(await search_rows(db))


def _resolve_key(data: SearchSettingsInput, saved: SearchConfig | None, *, testing: bool = False) -> str:
    if data.clear_api_key and data.api_key:
        raise ValueError("请只选择填写或清除 DeepSeek 密钥其中一项")
    key = "" if data.clear_api_key else data.api_key or (saved.api_key if saved else "")
    if key and not _valid_key(key):
        raise ValueError("请检查 DeepSeek 搜索 API 密钥格式")
    if not key and (testing or data.deepseek_enabled):
        raise ValueError("请填写 DeepSeek 搜索 API 密钥")
    return key


def test_connection(data: SearchSettingsInput, rows: list[SearchConfig]) -> SearchConnection:
    """An explicit probe can use a paused key. Never try another provider."""
    key = _resolve_key(data, _deepseek(rows), testing=True)
    _, results, timeout = _limits(rows)
    return SearchConnection("deepseek", key, results, min(20, timeout))


async def save_search_settings(db: AsyncSession, data: SearchSettingsInput, *,
                               rows: list[SearchConfig] | None = None) -> SearchSettingsPublic:
    if rows is None:
        rows = await search_rows(db, lock=True)
    saved = _deepseek(rows)
    key = _resolve_key(data, saved)
    if not saved and not key:
        return SearchSettingsPublic(deepseek_enabled=False, has_api_key=False)
    if not saved:
        if any(row.id == _DEEPSEEK_ID for row in rows):
            raise ValueError("已有 DeepSeek 搜索配置地址异常，未修改该配置")
        saved = SearchConfig()
        db.add(saved)
    # Move only an existing, verified DeepSeek credential on explicit save.
    # Other rows remain untouched and no old key survives an explicit clear.
    saved.max_queries_per_model, saved.max_results, saved.timeout_seconds = _limits(rows)
    saved.id, saved.provider, saved.api_base = _DEEPSEEK_ID, "deepseek", DEEPSEEK_BASE
    saved.search_engine, saved.api_key, saved.enabled = "search", key, data.deepseek_enabled
    await db.flush()
    return public_search_settings([saved])
