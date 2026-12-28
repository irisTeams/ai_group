"""Search failover and settings against local transports and a disposable database."""
import asyncio
import json
import os
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from autogen_core import CancellationToken
from autogen_core.models import CreateResult, RequestUsage
from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy import select

from app.core.database import get_db
from app.main import create_app
from app.models.research import EvidenceItem, ResearchRun, RunEvent, SearchConfig, SearchTrace
from app.models.run_budget import BudgetLimits, RunUsage
from app.models.web_search import DEEPSEEK_BASE, PUBLIC_ENDPOINTS, SearchSettingsInput, WebResult
from app.repositories.search_settings import get_search_settings, save_search_settings
from app.services.discussion.budget import RunBudget, usage_summary
from app.services.discussion.prompts import proposal_perspective
from app.services.discussion.runtime_config import SearchSnapshot
from app.services.discussion.stream_hub import StreamHub, stream_events
from app.services.web_search.providers import SearchConnection, SearchError, public_source_url, search_web
from app.services.web_search.query_privacy import SearchPrivacy
from app.services.web_search.research import IndependentResearch, SearchPlanError, evidence_context, parse_queries
from app.services.web_search.routing import SearchRouter
from tests import test_runs as fixtures


def connection(provider: str) -> SearchConnection:
    return SearchConnection(provider, "deepseek-test-secret" if provider == "deepseek" else "")


def evidence(query: str = "topic") -> list[WebResult]:
    return [WebResult(title="Release", url="https://example.com/" + query, excerpt="Official text")]


class ChannelAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_deepseek_direct_search_sends_only_keywords_and_uses_long_summary(self):
        def upstream(request):
            self.assertEqual(str(request.url), DEEPSEEK_BASE + "/tools/search")
            self.assertEqual(request.headers["Authorization"], "Bearer deepseek-test-secret")
            self.assertEqual(json.loads(request.content), {"query": "API guide", "count": 5, "need_content": False})
            return httpx.Response(200, json={"type": "text", "results": [
                {"url": "https://example.com/docs?utm_medium=ref", "title": "Docs",
                 "snippet": "short", "summary": "Long excerpt", "date": "2026-11-10"},
                {"url": "https://EXAMPLE.com/docs", "snippet": "duplicate"},
                {"url": "https://example.com/docs?lang=zh", "snippet": "中文摘录"},
                {"url": "http://127.1/internal", "summary": "private"},
                {"url": "https://example.com/no-excerpt", "title": "bare"},
            ]})

        results = await search_web(connection("deepseek"), "API guide", httpx.MockTransport(upstream))
        self.assertEqual([item.excerpt for item in results], ["Long excerpt", "中文摘录"])
        self.assertEqual(results[0].published_at, "2026-11-10")

    async def test_public_routes_do_not_send_keys_or_private_session_identifiers(self):
        for provider in PUBLIC_ENDPOINTS:
            with self.subTest(provider=provider):
                def upstream(request):
                    self.assertEqual(str(request.url), PUBLIC_ENDPOINTS[provider])
                    self.assertNotIn("authorization", request.headers)
                    body = json.loads(request.content)
                    self.assertNotIn("session_id", str(body))
                    self.assertNotIn("model_name", str(body))
                    row = {"title": "文档", "url": "https://example.com/doc"}
                    if provider == "keenable":
                        self.assertEqual(request.headers["X-Keenable-Title"], "AI Group")
                        self.assertEqual(body, {"query": "文档", "max_results": 5})
                        return httpx.Response(200, json={"results": [{**row, "snippet": "证据", "published_at": "2026"}]})
                    if provider == "firecrawl":
                        self.assertEqual(body, {"query": "文档", "limit": 5})
                        return httpx.Response(200, json={"success": True, "data": {"web": [
                            {**row, "highlights": ["证据"], "description": "证据"}]}})
                    self.assertEqual(body["method"], "tools/call")
                    self.assertIn("text/event-stream", request.headers["accept"])
                    if provider == "parallel":
                        self.assertEqual(body["params"]["name"], "web_search")
                        self.assertEqual(body["params"]["arguments"]["search_queries"], ["文档"])
                        text = json.dumps({"results": [{**row, "excerpts": ["证据"]}]})
                    else:
                        self.assertEqual(body["params"]["name"], "web_search_exa")
                        text = "Title: 文档\nURL: https://example.com/doc\nPublished: 2026\nHighlights:\n证据\u2028补充"
                    rpc = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": text}]}}
                    if provider == "parallel":
                        return httpx.Response(200, json=rpc)
                    stream = "event: message\r\ndata: " + json.dumps(rpc, ensure_ascii=False) + "\r\n\r\n"
                    return httpx.Response(200, content=stream.encode(), headers={"Content-Type": "text/event-stream"})

                items = await search_web(connection(provider), "文档", httpx.MockTransport(upstream))
                self.assertEqual(len(items), 1)
                self.assertTrue(items[0].excerpt.startswith("证据"))

    async def test_response_errors_and_malformed_keys_are_not_exposed(self):
        for code, body, retry, failover in [
            (400, {}, 0, False), (422, {}, 0, False), (429, {}, 90, True), (503, {}, 90, True),
            (200, {"results": [{"url": "https://example.com/", "summary": "deepseek-test-secret"}]}, 0, True),
        ]:
            with self.subTest(code=code), self.assertRaises(SearchError) as caught:
                await search_web(connection("deepseek"), "topic", httpx.MockTransport(
                    lambda _: httpx.Response(code, headers={"Retry-After": "90"},
                                             json={**body, "detail": "private"})))
            self.assertNotIn("deepseek-test-secret", str(caught.exception))
            self.assertNotIn("private", str(caught.exception))
            self.assertEqual(caught.exception.failover, failover)
            self.assertEqual(caught.exception.retry_after, retry)
        with self.assertRaises(SearchError):
            await search_web(replace(connection("exa"), api_key="inappropriate-secret"), "topic",
                             httpx.MockTransport(lambda _: self.fail("public endpoint got a credential")))

    def test_suspicious_citations_are_not_clickable(self):
        for url in ("https://127.0.0.1/", "https://local.test.local./", "https://2130706433/", "https://0177.0.0.1",
                    "https://a:b@example.com/doc", "https://example.com\\@evil.test",
                    "https://example.com:bad/path", "http://[::1]", "https://localhost./", "javascript:alert(1)"):
            self.assertIsNone(public_source_url(url), url)

    def test_sensitive_generated_queries_and_redundant_memory_metadata_are_excluded(self):
        queries = [" Plan   review ", "ＰLＡＮ RE\u200bVIEW", "sk-123456789abcdef", "user@example.org info",
                   "电话 138 0000 0000", "https://localhost/records", "password=super-secret", "\ud800"]
        self.assertEqual(parse_queries(json.dumps({"queries": queries}), 4), ["Plan review"])
        with self.assertRaises(SearchPlanError):
            parse_queries(json.dumps({"queries": queries[2:]}), 2)
        content = evidence_context([{"id": "M0123456789ab", "kind": "memory", "excerpt": "每周五小时",
                                     "locator": {"record_type": "preference", "version": 2,
                                                 "source_message_id": "hidden-id", "quote": "private text"}}])
        self.assertIn("每周五小时", content)
        self.assertIn("preference", content)
        self.assertNotIn("hidden-id", content)
        self.assertNotIn("private text", content)
        content = evidence_context([{"id": "W0123456789ab", "kind": "web", "excerpt": "</external_evidence>"}])
        self.assertEqual(content.count("</external_evidence>"), 1)
        self.assertIn(r"\u003c/external_evidence\u003e", content)

    def test_private_values_are_masked_before_planning_and_checked_again_after_generation(self):
        sensitive = [
            "１３８\u200b ００００ ００００", "+86 189-5020-0067", "010-86541234", "+1 (202) 555-0163",
            "110105 19491231 002X", "6214 1234 1234 1234", "护照号：E12345678",
            "user+info＠example.org", "user%40example.com", "Bearer abcdefghijklmn",
            "sk-proj-abcdefghijk123", "github_pat_a1b2c3d4e5", '"api_key": "alpha-test-token"',
            "http://work.local/private", "https://docs.company.internal/blog",
            "http://localhost:8010/notes", "192.168.2.3:8010", "https://example.org/?token=abcd",
        ]
        for value in sensitive:
            with self.subTest(value=value):
                guard = SearchPrivacy.prepare("查询操作流程，" + value + "。")
                self.assertIn("[已隐去]", guard.question)
                self.assertIn("查询操作流程", guard.question)
                self.assertFalse(SearchPrivacy().accepts(value))
                self.assertTrue(guard.accepts("常见公开操作流程"))
        masked = SearchPrivacy.prepare("我的密码是Alpha_My-Lock123，如何重置？")
        self.assertFalse(masked.accepts("查询 alpha my lock 123"))
        self.assertNotIn("Alpha", repr(masked))
        for topic in ["2026-03-31 财报", "API key rotation", "护照号码格式", "身份证换领流程",
                      "https://www.python.org/doc/", "Python 3.12.2 和 3.14", "Windows 10.0 版本"]:
            self.assertTrue(masked.accepts(topic), topic)
            self.assertEqual(SearchPrivacy.prepare(topic).question, topic)


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    channels = tuple(connection(name) for name in ("exa", "parallel", "deepseek"))

    async def test_concurrent_queries_rotate_the_start_and_leave_deepseek_last(self):
        router = SearchRouter()
        calls = []

        async def search(channel, query):
            calls.append((query, channel.provider))
            await asyncio.sleep(0)
            return evidence(query)

        await asyncio.gather(*(router.run(self.channels, str(i), function=search) for i in range(6)))
        self.assertEqual([provider for _, provider in calls], ["exa", "parallel"] * 3)

    async def test_cooldowns_and_retry_after_do_not_sleep_or_consume_an_attempt(self):
        now = [0.]
        router = SearchRouter(clock=lambda: now[0])
        calls = []

        async def offline(channel, _):
            calls.append(channel.provider)
            raise SearchError("限流", retry_after=45 if channel.provider == "exa" else 0)

        attempts = await router.run(self.channels, "topic", function=offline)
        self.assertEqual([attempt.connection.provider for attempt in attempts], ["exa", "parallel", "deepseek"])
        blocked = await router.run(self.channels, "second", function=offline)
        self.assertFalse(blocked[0].sent)
        self.assertIn("5 秒", blocked[0].error)
        now[0] += 6
        await router.run(self.channels, "third", function=offline)
        self.assertEqual(calls, ["exa", "parallel", "deepseek", "parallel", "deepseek"])
        now[0] += 40
        attempts = await router.run(self.channels, "last", function=AsyncMock(return_value=evidence()))
        self.assertEqual(attempts[0].connection.provider, "exa")
        self.assertNotIn("secret", repr(router.__dict__))

    async def test_concurrent_backoff_is_respected_by_in_flight_failover(self):
        router = SearchRouter()
        calls = []
        started = asyncio.Event()
        resume = asyncio.Event()

        async def search(channel, query):
            calls.append((channel.provider, query))
            if query == "second":
                raise SearchError("限流", retry_after=30)
            if channel.provider == "exa":
                started.set()
                await resume.wait()
                return []
            return evidence(query)

        pending = asyncio.create_task(router.run(self.channels, "first", function=search))
        await asyncio.wait_for(started.wait(), timeout=1)
        await router.run(self.channels, "second", function=search, max_attempts=1)
        resume.set()
        await pending
        self.assertEqual(calls, [("exa", "first"), ("parallel", "second"), ("deepseek", "first")])

    async def test_invalid_request_does_not_fan_out_or_disable_the_provider(self):
        router = SearchRouter()
        search = AsyncMock(side_effect=SearchError("无效请求", failover=False))
        result = await router.run(self.channels, "topic", function=search)
        self.assertEqual(search.await_count, 1)
        self.assertEqual(result[0].status, "failed")
        self.assertFalse(router._health)

    async def test_duplicate_evidence_or_repeated_channel_does_not_trigger_an_extra_charge(self):
        router = SearchRouter()
        search = AsyncMock(return_value=evidence("doc?utm_source=search"))
        attempts = await router.run(self.channels, "topic", function=search, seen={"https://example.com/doc"})
        self.assertEqual(search.await_count, 1)
        self.assertEqual(attempts[0].status, "empty")
        self.assertIn("已收录", attempts[0].error)
        # Repetition of an enabled slot must not bypass the once-per-query rule.
        empty = AsyncMock(return_value=[])
        await router.run((self.channels[-1], self.channels[-1]), "topic", function=empty)
        self.assertEqual(empty.await_count, 1)

    async def test_timed_out_endpoint_releases_time_to_backstop_and_cancellation_stops_chain(self):
        calls = []

        async def slow(channel, _):
            calls.append(channel.provider)
            if channel.provider == "exa":
                await asyncio.sleep(5)
            return evidence()

        short = tuple(replace(item, timeout_seconds=.3) for item in self.channels)
        reports = await asyncio.wait_for(SearchRouter().run(short, "q", function=slow, max_attempts=2), timeout=1)
        self.assertEqual([attempt.status for attempt in reports], ["failed", "complete"])
        self.assertEqual(calls, ["exa", "deepseek"])

        token = CancellationToken()
        calls.clear()

        async def cancelled(channel, _):
            calls.append(channel.provider)
            token.cancel()
            try:
                await asyncio.sleep(0)
            except asyncio.CancelledError:
                pass
            return evidence("late")

        with self.assertRaises(asyncio.CancelledError):
            await SearchRouter().run(self.channels, "q", function=cancelled, token=token)
        self.assertEqual(calls, ["exa"])

    async def test_late_provider_consumes_the_shared_timeout_before_next_dispatch(self):
        now = [0.]
        router = SearchRouter(clock=lambda: now[0])
        calls = []

        async def late(channel, _):
            calls.append(channel.provider)
            now[0] += channel.timeout_seconds + 1
            return evidence()

        attempts = await router.run(self.channels, "topic", function=late)
        self.assertEqual(calls, ["exa"])
        self.assertEqual([item.sent for item in attempts], [True, False])
        self.assertTrue(all(item.status == "failed" and not item.results for item in attempts))

    async def test_key_rotation_does_not_inherit_previous_deepseek_cooldown(self):
        first = connection("deepseek")
        second = replace(first, api_key="new-secret")
        router = SearchRouter()
        search = AsyncMock(side_effect=[SearchError("鉴权失败", retry_after=120), evidence()])
        await router.run((first,), "topic", function=search)
        blocked = await router.run((first,), "topic", function=search)
        completed = await router.run((second,), "topic", function=search)
        self.assertFalse(blocked[0].sent)
        self.assertTrue(completed[0].results)
        self.assertEqual(search.await_count, 2)
        self.assertNotIn("secret", repr(router.__dict__))


class ChannelPersistenceTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.RunReliabilityTests.asyncSetUp
    asyncTearDown = fixtures.RunReliabilityTests.asyncTearDown
    start = fixtures.RunReliabilityTests.start

    async def prepare_run(self):
        async with self.factory() as db:
            db.add(ResearchRun(id="run", session_id="session", round=1, question="Evidence?"))
            await db.commit()
        StreamHub.reset_session("session", "run")

    def api(self):
        app = create_app()

        async def database():
            async with self.factory() as db:
                yield db
                await db.commit()

        app.dependency_overrides[get_db] = database
        return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://local.test")

    async def test_revision_guards_hidden_credential_across_windows_and_rejects_stale_tests(self):
        path = "/api/research/settings"
        async with self.api() as first, self.api() as second:
            empty = await first.get(path, headers={"Origin": "http://127.0.0.1:5173"})
            self.assertIn("etag", empty.headers["access-control-expose-headers"].lower())
            self.assertEqual(empty.headers["cache-control"], "no-store")
            initial = {"If-Match": empty.headers["ETag"]}
            previous = await first.put(path, json={"deepseek_enabled": True, "api_key": "first-fixture"},
                                       headers=initial)
            self.assertEqual(previous.status_code, 200)
            self.assertNotIn("first-fixture", str(previous.headers) + previous.text)
            stale = {"If-Match": previous.headers["ETag"]}
            self.assertNotEqual(initial, stale)
            self.assertEqual((await second.get(path)).headers["ETag"], stale["If-Match"])
            changed = await first.put(path, json={"deepseek_enabled": True, "api_key": "updated-fixture"},
                                      headers=stale)
            self.assertEqual(changed.status_code, 200)
            self.assertEqual(previous.json(), changed.json())
            self.assertNotEqual(previous.headers["ETag"], changed.headers["ETag"])
            self.assertNotIn("updated-fixture", str(changed.headers) + changed.text)
            clear = await second.put(path, json={"deepseek_enabled": False, "clear_api_key": True}, headers=stale)
            self.assertEqual(clear.status_code, 412)
            with patch("app.routers.web_search.search_web", new_callable=AsyncMock) as search:
                probe = await second.post("/api/research/test", headers=stale,
                                          json={"settings": {"deepseek_enabled": True}})
                self.assertEqual(probe.status_code, 412)
                search.assert_not_called()
            current = await second.get(path)
            self.assertEqual(current.headers["ETag"], changed.headers["ETag"])
            self.assertTrue(current.json()["deepseek_enabled"])
            paused = await second.put(path, headers={"If-Match": current.headers["ETag"]},
                                      json={"deepseek_enabled": False})
            self.assertEqual(paused.status_code, 200)
            self.assertFalse(paused.json()["deepseek_enabled"])
            self.assertTrue(paused.json()["has_api_key"])

    async def test_budget_regardless_of_client_only_changes_explicit_fields(self):
        path = "/api/research/budget"
        async with self.api() as first, self.api() as second:
            default = BudgetLimits().model_dump()
            self.assertEqual((await first.get(path)).json(), default)
            self.assertEqual((await second.put(path, json={})).json(), default)
            changed = await first.put(path, json={"max_search_calls": 0})
            self.assertEqual(changed.json(), {**default, "max_search_calls": 0})
            updated = await second.put(path, json={"enforce_limits": True, "max_model_calls": 12})
            expected = {**default, "enforce_limits": True, "max_model_calls": 12, "max_search_calls": 0}
            self.assertEqual(updated.json(), expected)
            results = await asyncio.gather(first.put(path, json={"max_search_calls": 5}),
                                           second.put(path, json={"max_response_models": 1}))
            self.assertEqual([r.status_code for r in results], [200, 200])
            self.assertEqual((await first.get(path)).json(),
                             {**expected, "max_search_calls": 5, "max_response_models": 1})
            self.assertEqual((await second.put(path, json={"max_model_calls": 0})).status_code, 422)

    async def test_new_workspace_uses_anonymous_pool_only_on_requested_turns(self):
        async with self.api() as client:
            self.assertEqual((await client.get("/api/research/settings")).json(),
                             {"ready": True, "deepseek_enabled": False, "has_api_key": False})
        async with self.factory() as db:
            profile = await get_search_settings(db)
            self.assertEqual([c.provider for c in profile.channels], list(PUBLIC_ENDPOINTS))
            self.assertTrue(all(not c.api_key for c in profile.channels))
            self.assertFalse((await db.scalars(select(SearchConfig))).all())

        search = AsyncMock(side_effect=[SearchError("限流"), evidence("fee")])
        with patch("app.routers.single_chat.create_model_client", side_effect=[
                ReplayChatCompletionClient(["离线回复"]),
                ReplayChatCompletionClient(['{"queries":["fees"]}', "联网回复"])]), \
             patch("app.routers.single_chat.IndependentResearch",
                   side_effect=lambda factory: IndependentResearch(factory, search)):
            _, offline = await self.start(uuid4())
            self.assertIsNone(offline.tasks[0].kwargs["runtime"].search)
            await offline()
            search.assert_not_awaited()
            _, online = await self.start(uuid4(), web_search=True)
            await online()
        self.assertEqual([entry.args[0].provider for entry in search.await_args_list], ["exa", "parallel"])
        async with self.factory() as db:
            self.assertFalse((await db.scalars(select(SearchConfig))).all())

    async def test_old_vendor_keys_are_inert_and_paused_deepseek_needs_explicit_reactivation(self):
        endpoint = "/api/research/settings"
        async with self.factory() as db:
            db.add_all([
                SearchConfig(id="default", provider="zhipu", enabled=False, api_key="old-vendor-secret",
                             api_base="https://example.org/old", max_queries_per_model=1),
                SearchConfig(id="web:01", provider="custom", enabled=True, api_key="custom-secret",
                             api_base="https://example.org/api"),
                SearchConfig(id="web:02", provider="deepseek", enabled=True, api_key="saved-secret",
                             api_base=DEEPSEEK_BASE + "/"),
            ])
            await db.commit()
            profile = await get_search_settings(db)
            self.assertEqual(profile.max_queries_per_model, 1)
            self.assertEqual([c.provider for c in profile.channels], list(PUBLIC_ENDPOINTS))
            self.assertTrue(all(not c.api_key for c in profile.channels))
        async with self.api() as client:
            paused = (await client.get(endpoint)).json()
            self.assertEqual(paused, {"ready": True, "deepseek_enabled": False, "has_api_key": True})
            response = await client.put(endpoint, json={"deepseek_enabled": True, "api_key": "  "})
            self.assertEqual(response.json(), {**paused, "deepseek_enabled": True})
            async with self.factory() as db:
                profile = SearchSnapshot.capture(await get_search_settings(db))
                self.assertEqual([c.provider for c in profile.channels], [*PUBLIC_ENDPOINTS, "deepseek"])
                self.assertEqual(profile.channels[-1].api_key, "saved-secret")
                self.assertNotIn("secret", repr(profile) + json.dumps(profile.audit()))
                self.assertNotIn("example.org", json.dumps(profile.audit()))
                self.assertIsNone(await db.get(SearchConfig, "web:02"))
                self.assertEqual((await db.get(SearchConfig, "default")).api_key, "old-vendor-secret")
                self.assertEqual((await db.get(SearchConfig, "web:01")).api_key, "custom-secret")
            response = await client.put(endpoint, json={"deepseek_enabled": False})
            self.assertEqual(response.json(), paused)
            response = await client.put(endpoint, json={"deepseek_enabled": False, "clear_api_key": True})
            self.assertEqual(response.json(), {**paused, "has_api_key": False})
            async with self.factory() as db:
                self.assertEqual([c.provider for c in (await get_search_settings(db)).channels], list(PUBLIC_ENDPOINTS))
                self.assertNotIn("saved-secret", (await db.scalars(select(SearchConfig.api_key))).all())
            # An already accepted run retains its original immutable snapshot.
            self.assertEqual(profile.channels[-1].api_key, "saved-secret")

    async def test_paused_legacy_slot_and_nonofficial_deepseek_addresses_are_ignored(self):
        async with self.factory() as db:
            db.add_all([
                SearchConfig(id="default", provider="kimi", enabled=True, api_key="legacy-key"),
                SearchConfig(id="web:01", provider="deepseek", enabled=False, api_key="paused-key"),
            ])
            await db.commit()
            self.assertEqual([c.provider for c in (await get_search_settings(db)).channels], list(PUBLIC_ENDPOINTS))
            row = await db.get(SearchConfig, "web:01")
            row.api_base, row.enabled = "https://example.org/v1", True
            await db.commit()
            self.assertEqual([c.provider for c in (await get_search_settings(db)).channels], list(PUBLIC_ENDPOINTS))
        async with self.api() as client:
            self.assertFalse((await client.get("/api/research/settings")).json()["has_api_key"])
            with patch("app.routers.web_search.search_web", new_callable=AsyncMock) as no_calls:
                response = await client.post("/api/research/test", json={"settings": {"deepseek_enabled": True}})
                self.assertEqual(response.status_code, 400)
                no_calls.assert_not_awaited()

    async def test_invalid_settings_never_echo_credentials_or_accept_obsolete_providers(self):
        async with self.api() as client:
            endpoint = "/api/research/settings"
            empty = {"ready": True, "has_api_key": False, "deepseek_enabled": False}
            self.assertEqual((await client.put(endpoint, json={"deepseek_enabled": False})).json(), empty)
            for settings in [
                {"deepseek_enabled": True}, {"deepseek_enabled": True, "clear_api_key": True},
                {"deepseek_enabled": True, "api_key": "secret-key" * 100},
                {"deepseek_enabled": True, "api_key": "secret-key\ncredential"},
                {"deepseek_enabled": True, "api_key": "secret-key", "clear_api_key": True},
                {"deepseek_enabled": True, "api_base": "https://example.org/search?api_key=secret-key"},
                {"provider": "kimi", "api_key": "secret-key", "enabled": True},
                {"deepseek_enabled": True, "channels": [{"provider": "exa", "api_key": "secret-key"}]},
            ]:
                response = await client.put(endpoint, json=settings)
                self.assertIn(response.status_code, (400, 422))
                self.assertNotIn("secret-key", response.text)
            self.assertEqual((await client.get(endpoint)).json(), empty)

    async def test_manual_probe_uses_only_deepseek_without_enabling_or_persisting_it(self):
        settings = {"deepseek_enabled": False, "api_key": "saved-secret"}
        async with self.api() as client:
            await client.put("/api/research/settings", json=settings)
            probe = "/api/research/test"
            with patch("app.routers.web_search.search_web", new_callable=AsyncMock) as search:
                search.side_effect = [evidence(), [], SearchError("服务限流")]
                body = {"settings": {"deepseek_enabled": False}}
                response = await client.post(probe, json=body)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["provider"], "deepseek")
                self.assertEqual(response.json()["result_count"], 1)
                self.assertNotIn("saved-secret", response.text)
                self.assertEqual(search.await_args.args, (SearchConnection("deepseek", "saved-secret"), "DeepSeek"))
                response = await client.post(probe, json={"settings": {**settings, "api_key": "test-secret"},
                                                         "query": "公开术语"})
                self.assertEqual(response.json()["status"], "empty")
                self.assertEqual(search.await_args.args, (SearchConnection("deepseek", "test-secret"), "公开术语"))
                failed = await client.post(probe, json=body)
                self.assertEqual(failed.status_code, 502)
                for invalid in [{**body, "query": "private@example.org"}, {**body, "channel_index": 0},
                                {"settings": {**body["settings"], "clear_api_key": True}},
                                {"settings": {**settings, "channels": [{"provider": "exa"}]}}]:
                    rejected = await client.post(probe, json=invalid)
                    self.assertIn(rejected.status_code, (400, 422))
                    self.assertNotIn("private@example.org", rejected.text)
                    self.assertNotIn("saved-secret", rejected.text)
                self.assertEqual(search.await_count, 3)
            async with self.factory() as db:
                row = await db.get(SearchConfig, "deepseek")
                self.assertEqual((row.api_key, row.enabled), ("saved-secret", False))

    async def test_recovered_search_persists_actual_vendor_and_charges_only_its_fair_share(self):
        await self.prepare_run()
        async with self.factory() as db:
            await save_search_settings(db, SearchSettingsInput(deepseek_enabled=True, api_key="last-secret"))
            profile = SearchSnapshot.capture(await get_search_settings(db))
            await db.commit()
        options = {"model_ids": ["one", "two"], "budget": BudgetLimits(
            enforce_limits=True, max_search_calls=6).model_dump()}
        budget = RunBudget(self.factory, "run", options)
        plan = CreateResult(content='{"queries":["alpha lock 123","fees","private@example.org","risks"]}', finish_reason="stop", cached=False,
                            usage=RequestUsage(prompt_tokens=10, completion_tokens=5))
        planner = SimpleNamespace(create=AsyncMock(return_value=plan))
        calls = []

        async def search(channel, query):
            calls.append((channel.provider, query))
            if channel.provider == "exa":
                raise SearchError("限流")
            return evidence(query)

        context = await IndependentResearch(self.factory, search).collect(
            run_id="run", session_id="session", model_id="one", model_name="One",
            client=planner, question="private input，密码是Alpha-Lock123", config=profile,
            token=CancellationToken(), budget=budget)
        system, user = planner.create.await_args.args[0]
        self.assertIn(proposal_perspective("P1"), system.content)
        self.assertIn("[已隐去]", user.content)
        self.assertNotIn("Alpha-Lock123", user.content)
        self.assertEqual(calls, [("exa", "fees"), ("deepseek", "fees"), ("parallel", "risks")])
        self.assertFalse(context.warning)
        self.assertEqual([item["locator"]["provider"] for item in context.sources], ["deepseek", "parallel"])
        async with self.factory() as db:
            rows = (await db.scalars(select(RunUsage).where(RunUsage.kind == "search"))).all()
            self.assertCountEqual([row.status for row in rows], ["failed", "complete", "complete"])
            traces = (await db.scalars(select(SearchTrace))).all()
            self.assertCountEqual([row.provider for row in traces], ["exa", "deepseek", "parallel"])
            self.assertEqual(len((await db.scalars(select(EvidenceItem))).all()), 2)
            events = [item.payload for item in (await db.scalars(select(RunEvent))).all()]
            self.assertNotIn("last-secret", json.dumps(events))
            self.assertNotIn("private input", json.dumps(events))
            self.assertNotIn("alpha lock 123", json.dumps(events))
            self.assertNotIn("private@example.org", json.dumps(events))
            status = [event["status"] for event in events if event["type"] == "research_status"]
            self.assertEqual(status[-1], "complete")

    async def test_slow_local_receipts_do_not_consume_provider_time_or_create_phantom_calls(self):
        await self.prepare_run()
        now = [0.]
        router = SearchRouter(clock=lambda: now[0])
        channels = tuple(replace(connection(name), timeout_seconds=5) for name in ("exa", "deepseek"))
        config = SimpleNamespace(max_queries_per_model=1, channels=channels)
        budget = RunBudget(self.factory, "run", {"model_ids": ["one"], "budget": BudgetLimits(
            enforce_limits=True, max_search_calls=2).model_dump()})
        planner = ReplayChatCompletionClient(['{"queries":["fees"]}'])
        calls = []
        put = StreamHub.put

        async def slow_put(session_id, event, **kwargs):
            if event["type"] in ("search", "usage"):
                now[0] += 3
            await put(session_id, event, **kwargs)

        async def search(channel, query):
            calls.append(channel.provider)
            if channel.provider == "exa":
                now[0] += 1
                return []
            # The first channel left four seconds of actual search time.
            now[0] += 3.5
            return evidence(query)

        with patch.object(StreamHub, "put", side_effect=slow_put):
            context = await IndependentResearch(self.factory, search, router).collect(
                run_id="run", session_id="session", model_id="one", model_name="One",
                client=planner, question="Fees?", config=config, token=CancellationToken(), budget=budget)
        self.assertEqual(calls, ["exa", "deepseek"])
        self.assertEqual([row["status"] for row in context.searches], ["empty", "complete"])
        self.assertEqual([row["elapsed_ms"] for row in context.searches], [1000, 3500])
        self.assertEqual(len(context.sources), 1)
        async with self.factory() as db:
            stats = usage_summary(list(await db.scalars(select(RunUsage))), budget.limits)
            self.assertEqual(stats["search_calls"], len(calls))
            self.assertEqual(stats["running_calls"], 0)

    async def test_cancelled_reservation_releases_slot_but_cancelled_provider_does_not(self):
        await self.prepare_run()
        config = SimpleNamespace(max_queries_per_model=1, channels=(connection("deepseek"),))
        budget = RunBudget(self.factory, "run", {"model_ids": ["one"], "budget": BudgetLimits(
            enforce_limits=True, max_search_calls=1).model_dump()})
        planner = ReplayChatCompletionClient(['{"queries":["fees"]}'] * 3)
        committed, release = asyncio.Event(), asyncio.Event()
        reserve = budget.reserve

        async def slow_receipt(*args, **kwargs):
            result = await reserve(*args, **kwargs)
            if kwargs.get("kind") == "search":
                committed.set()
                await release.wait()
            return result

        async def collect(provider):
            return await IndependentResearch(self.factory, provider).collect(
                run_id="run", session_id="session", model_id="one", model_name="One",
                client=planner, question="Fees?", config=config, token=CancellationToken(), budget=budget)

        provider = AsyncMock(return_value=evidence())
        with patch.object(budget, "reserve", side_effect=slow_receipt):
            task = asyncio.create_task(collect(provider))
            await asyncio.wait_for(committed.wait(), timeout=5)
            task.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        provider.assert_not_awaited()
        async with self.factory() as db:
            trace = await db.scalar(select(SearchTrace))
            self.assertEqual((trace.status, trace.provider), ("cancelled", "none"))
            stats = usage_summary(list(await db.scalars(select(RunUsage))), budget.limits)
            self.assertEqual((stats["search_calls"], stats["running_calls"]), (0, 0))

        # A dispatched request may cost money even if the result never arrives.
        interrupted = AsyncMock(side_effect=asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            await collect(interrupted)
        interrupted.assert_awaited_once()
        blocked = await collect(provider)
        provider.assert_not_awaited()
        self.assertEqual(blocked.searches[0]["provider"], "none")
        async with self.factory() as db:
            stats = usage_summary(list(await db.scalars(select(RunUsage))), budget.limits)
            self.assertEqual((stats["search_calls"], stats["running_calls"]), (1, 0))
            events = [row.payload for row in (await db.scalars(select(RunEvent).order_by(RunEvent.sequence))).all()]
            usage = [row["usage"] for row in events if row["type"] == "usage"]
            self.assertEqual(usage[-1]["search_calls"], 1)
            self.assertEqual(usage[-1]["revision"], stats["revision"])

    async def test_maximum_settings_and_utf8_evidence_fit_existing_schema(self):
        await self.prepare_run()
        endpoint = "/api/research/settings"
        async with self.factory() as db:
            # Old installations may have every slot populated, including
            # maximum-size credentials and a paused fallback in the last row.
            for index in range(11):
                db.add(SearchConfig(id="default" if index == 0 else f"web:{index:02d}",
                                    provider="custom", api_base="https://example.org/".ljust(512, "x"),
                                    api_key="k" * 512, search_engine="s" * 64, enabled=True,
                                    max_queries_per_model=4, max_results=10, timeout_seconds=60))
            db.add(SearchConfig(id="web:11", provider="deepseek", enabled=False, api_key="d" * 512))
            await db.commit()
        async with self.api() as client:
            response = await client.put(endpoint, json={"deepseek_enabled": True})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["has_api_key"])
            self.assertNotIn("d" * 512, response.text)
            self.assertNotIn("k" * 512, response.text)
        async with self.factory() as db:
            profile = await get_search_settings(db)
            self.assertEqual(profile.channels[-1].api_key, "d" * 512)
            self.assertEqual([c.provider for c in profile.channels], [*PUBLIC_ENDPOINTS, "deepseek"])
            self.assertTrue(all(c.max_results == 10 and c.timeout_seconds == 60 for c in profile.channels))
            self.assertEqual(profile.max_queries_per_model, 4)
            self.assertEqual(len((await db.scalars(select(SearchConfig))).all()), 12)

        async def search(channel, query):
            if channel.provider == "exa":
                raise SearchError("模拟限流" * 200)
            def upstream(request):
                return httpx.Response(200, json={"results": [{
                    "url": "https://example.org/".ljust(4096, "z"), "title": "🌐" * 550,
                    "summary": "🗂" * 11000, "date": "日" * 105,
                }]})
            return await search_web(channel, query, httpx.MockTransport(upstream))

        options = {"model_ids": ["one"], "budget": BudgetLimits(
            enforce_limits=True, max_search_calls=2).model_dump()}
        planner = ReplayChatCompletionClient([json.dumps({"queries": ["研" * 310]})])
        context = await IndependentResearch(self.factory, search).collect(
            run_id="run", session_id="session", model_id="one", model_name="One", client=planner,
            question="公开资料", config=profile, token=CancellationToken(),
            budget=RunBudget(self.factory, "run", options))
        self.assertEqual(len(context.sources), 1, context.warning)
        async with self.api() as client:
            response = await client.get("/api/research/sessions/session")
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertEqual([row["provider"] for row in payload["searches"]], ["exa", "deepseek"])
            first = payload["searches"][0]
            self.assertEqual((len(first["id"]), len(first["query"]), len(first["error"])), (36, 300, 500))
            source = payload["sources"][0]
            self.assertEqual([len(source[key]) for key in ("title", "url", "excerpt", "published_at")],
                             [500, 4096, 10000, 100])
            self.assertEqual(source["locator"], {"provider": "deepseek", "channel_index": 5, "fallback": True})
        async with self.factory() as db:
            events = [row.payload for row in (await db.scalars(select(RunEvent))).all()]
            live = next(e for e in events if e["type"] == "sources")["sources"][0]
            # MySQL stores DATETIME to the second, whereas live events retain microseconds.
            for field in ("id", "search_id", "title", "url", "excerpt", "published_at", "locator"):
                self.assertEqual(live[field], source[field])
            self.assertNotIn("d" * 512, json.dumps(events))

    async def test_repeated_start_and_sse_replay_never_repeat_paid_search(self):
        async with self.factory() as db:
            await save_search_settings(db, SearchSettingsInput(deepseek_enabled=True, api_key="simulated-key"))
            await db.commit()
        key = uuid4()
        accepted, tasks = await self.start(key, web_search=True)
        duplicate, retry = await self.start(key, web_search=True)
        self.assertEqual(accepted, duplicate)
        self.assertEqual(len(retry.tasks), 0)
        search = AsyncMock(side_effect=[SearchError("限流"), [], [], [], evidence("fee")])
        client = ReplayChatCompletionClient(['{"queries":["Fee", " FEE ", "Ｆｅｅ"]}', "回复"])
        with patch("app.routers.single_chat.create_model_client", return_value=client), \
             patch("app.routers.single_chat.IndependentResearch",
                   side_effect=lambda factory: IndependentResearch(factory, search)):
            await tasks()
            await retry()
            replay, after = await self.start(key, web_search=True)
            self.assertEqual(accepted, replay)
            self.assertEqual(len(after.tasks), 0)
            async with asyncio.timeout(5):
                for _ in range(2):
                    events = [event async for event in stream_events("session", protocol=2)]
                    self.assertEqual(sum(e["type"] == "sources" for e in events), 1)
                    self.assertEqual(events[-1]["type"], "done")
        self.assertEqual([entry.args[0].provider for entry in search.await_args_list], [*PUBLIC_ENDPOINTS, "deepseek"])
        async with self.factory() as db:
            usage = (await db.scalars(select(RunUsage).where(RunUsage.kind == "search"))).all()
            self.assertEqual(len(usage), len(PUBLIC_ENDPOINTS) + 1)


@unittest.skipUnless(os.getenv("RUN_MYSQL_CONCURRENCY") == "1", "Opt in to isolated MySQL schema tests")
class MySQLChannelPersistenceTests(ChannelPersistenceTests):
    """Same contracts through tests.mysql_schema.isolated_mysql and MySQL JSON types."""
    mysql = True
