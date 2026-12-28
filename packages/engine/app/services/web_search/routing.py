"""Process-local round robin with bounded per-query failover and a final backstop."""
import asyncio
import hashlib
import math
import time
from collections import OrderedDict
from contextlib import nullcontext
from dataclasses import dataclass, field

from app.models.web_search import WebResult
from app.services.web_search.providers import SearchConnection, SearchError, search_web, source_key


@dataclass
class SearchAttempt:
    connection: SearchConnection
    status: str = "searching"
    error: str | None = None
    elapsed_ms: int = 0
    results: list[WebResult] = field(default_factory=list)
    sent: bool = False
    stop: bool = False
    fallback: bool = False

def _identity(connection: SearchConnection) -> bytes:
    # Replacing a DeepSeek key must not inherit the prior key's cooldown.
    values = (connection.provider, connection.api_key)
    return hashlib.sha256("\0".join(values).encode()).digest()


def _remember(cache, key, value):
    cache[key] = value
    cache.move_to_end(key)
    if len(cache) > 128:
        cache.popitem(last=False)


class SearchRouter:
    """Single-worker service. State transitions are synchronous between awaits."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._cursor = OrderedDict()
        self._health = OrderedDict()

    def _order(self, channels: tuple[SearchConnection, ...], limit: int) -> tuple[list[SearchConnection], int]:
        now = self.clock()
        ring, available, backstop, waiting = [], [], [], []
        seen = set()
        for connection in channels:
            key = _identity(connection)
            if key in seen:
                continue
            seen.add(key)
            if connection.provider != "deepseek":
                ring.append(key)
            until, _ = self._health.get(key, (0, 0))
            if until > now:
                waiting.append(until)
            elif connection.provider == "deepseek":
                backstop.append(connection)
            else:
                available.append((len(ring) - 1, connection))
        if not available and not backstop:
            return [], math.ceil(min(waiting) - now)
        if available:
            group = tuple(ring)
            cursor = self._cursor.get(group, 0)
            current = next((i for i, (slot, _) in enumerate(available) if slot >= cursor), 0)
            available = available[current:] + available[:current]
            _remember(self._cursor, group, (available[0][0] + 1) % len(group))
        ordinary = [connection for _, connection in available]
        # Under an explicit budget, keep the first call and reserve the final
        # available retry for DeepSeek. Never exceed this participant's share.
        if ordinary and backstop and limit > 1:
            ordinary = ordinary[:limit - 1]
        return (ordinary + backstop)[:limit], 0

    async def run(self, channels: tuple[SearchConnection, ...], query: str, *,
                  function=search_web, token=None, max_attempts: int | None = None,
                  observe=None, seen: set[str] | None = None) -> list[SearchAttempt]:
        if not channels or (max_attempts is not None and max_attempts < 1):
            raise ValueError("没有可用的搜索渠道或预算")
        if token and token.is_cancelled():
            raise asyncio.CancelledError()
        order, cooldown = self._order(channels, max_attempts or len(channels))
        attempts = []
        remaining = channels[0].timeout_seconds
        for index, connection in enumerate(order or channels[:1]):
            if token and token.is_cancelled():
                raise asyncio.CancelledError()
            # Another participant may have exhausted the quota while the
            # previous request was in flight.
            if index and self._health.get(_identity(connection), (0, 0))[0] > self.clock():
                continue
            attempt = SearchAttempt(connection, fallback=bool(index) or connection.provider == "deepseek")
            attempts.append(attempt)
            if cooldown:
                attempt.status, attempt.error = "failed", f"搜索渠道暂时不可用，约 {cooldown} 秒后可重试"
                attempt.stop = True
            if remaining <= 0:
                attempt.status, attempt.error = "failed", "本次检索已超时，未继续尝试其他渠道"
                attempt.stop = True
            async with observe(attempt) if observe else nullcontext():
                if not attempt.stop:
                    # Local trace writes and budget notifications are outside
                    # the shared provider timeout. Only charge actual call time.
                    allowance = remaining / (len(order) - index)
                    remaining -= await self._call(attempt, query, function, allowance, token, seen)
            if attempt.results or attempt.stop:
                break
        return attempts

    async def _call(self, attempt, query, function, allowance, token, seen) -> float:
        connection = attempt.connection
        key = _identity(connection)

        async def dispatch():
            if token and token.is_cancelled():
                raise asyncio.CancelledError()
            attempt.sent = True
            return await function(connection, query)

        started = self.clock()
        try:
            future = asyncio.create_task(dispatch())
            if token:
                token.link_future(future)
            try:
                results = await asyncio.wait_for(future, timeout=allowance)
                # A non-cooperative transport can return a late answer.
                if self.clock() - started > allowance:
                    raise TimeoutError()
            except TimeoutError:
                raise SearchError("搜索超时，未在限定时间内获得可用结果") from None
            if seen and results:
                results = [item for item in results if source_key(item.url) not in seen]
                if not results:
                    # Evidence already available to this participant is not an
                    # outage. A paid backstop should not be called to replace it.
                    attempt.stop = True
                    attempt.error = "该网页已收录，跳过重复资料"
            attempt.results = results
            attempt.status = "complete" if results else "empty"
            if self._health.get(key, (0, 0))[0] <= started:
                self._health.pop(key, None)
        except SearchError as error:
            attempt.status, attempt.error, attempt.stop = "failed", str(error), not error.failover
            if error.failover:
                until, failures = self._health.get(key, (0, 0))
                delay = max(error.retry_after, min(120, 5 * 2 ** min(failures, 5)))
                _remember(self._health, key, (max(until, self.clock() + delay), failures + 1))
        except Exception:
            # An unexpected adapter fault must not expose raw errors or keys.
            attempt.status, attempt.error = "failed", "搜索渠道未完成请求，请检查配置或网络"
        finally:
            elapsed = self.clock() - started
            attempt.elapsed_ms = round(elapsed * 1000)
            if token and token.is_cancelled():
                attempt.results = []
                raise asyncio.CancelledError()
        return elapsed


search_router = SearchRouter()
