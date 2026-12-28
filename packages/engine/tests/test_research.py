"""Search protocol and independent evidence integration without paid API calls."""
import asyncio
import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from autogen_core import CancellationToken
from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base, get_db
from app.main import create_app
from app.models.orm import Session, SessionMessage, ModelProvider, ModelConfig
from app.models.research import ResearchRun, EvidenceItem, SearchTrace, RunEvent
from app.models.web_search import PUBLIC_ENDPOINTS, WebResult
from app.repositories.search_settings import get_search_settings, search_profile
from app.services.discussion.stream_hub import StreamHub, stream_events
from app.services.web_search.providers import SearchConnection, SearchError, search_web
from app.services.web_search.research import IndependentResearch, resolve_citations


class SearchAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_obsolete_providers_cannot_dispatch_requests(self):
        for vendor in ("kimi", "zhipu", "custom", "https://example.org/search"):
            with self.subTest(vendor=vendor), self.assertRaises(SearchError):
                await search_web(SearchConnection(vendor, "secret-test"), "official release",
                                 httpx.MockTransport(lambda _: self.fail("Unexpected request")))

    async def test_deepseek_filters_unsafe_bare_and_duplicate_results(self):
        payload = {"results": [
            {"title": "Bad", "link": "javascript:alert(1)", "content": "unsafe"},
            {"title": "Local", "link": "http://127.0.0.1/admin", "content": "internal"},
            {"title": "Bare", "link": "https://example.com/bare"},
            {"title": "Fact", "link": "https://example.com/fact#one", "content": "Source text"},
            {"title": "Copy", "link": "https://example.com/fact#two", "content": "Source text"},
        ]}
        items = await search_web(SearchConnection("deepseek", "test"), "fact",
                                 httpx.MockTransport(lambda _: httpx.Response(200, json=payload)))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].url, "https://example.com/fact")

    async def test_upstream_errors_never_expose_body_or_key(self):
        for status in (401, 429, 500, 302):
            with self.subTest(status=status), self.assertRaises(SearchError) as caught:
                await search_web(SearchConnection("deepseek", "secret-test"), "query",
                    httpx.MockTransport(lambda _: httpx.Response(status, text="secret-test private upstream info")))
            self.assertNotIn("secret-test", str(caught.exception))
            self.assertNotIn("private", str(caught.exception))

    async def test_malformed_data_is_failure_and_empty_list_is_empty(self):
        connection = SearchConnection("keenable")
        with self.assertRaises(SearchError):
            await search_web(connection, "query", httpx.MockTransport(lambda _: httpx.Response(200, json={})))
        self.assertEqual(await search_web(connection, "query", httpx.MockTransport(
            lambda _: httpx.Response(200, json={"results": []}))), [])

    def test_citations_only_resolve_known_evidence(self):
        source = {"id": "W0123456789ab", "url": "https://example.com/page_(1)"}
        text, used, unknown = resolve_citations("Fact [W0123456789ab]. Claim [W999999999999].", [source])
        self.assertIn("https://example.com/page_%281%29", text)
        self.assertIn("来源未核实", text)
        self.assertEqual(used, [source["id"]])
        self.assertEqual(unknown, ["W999999999999"])


class ResearchPersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine("sqlite+aiosqlite:///" + Path(self.tmp.name, "test.db").as_posix())
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with self.factory() as db:
            db.add(Session(id="session", title="Research"))
            await db.flush()
            db.add(ResearchRun(id="run", session_id="session", round=1, question="Evidence?"))
            await db.commit()
        self.db_patch = patch("app.core.database.AsyncSessionLocal", self.factory)
        self.db_patch.start()
        StreamHub.reset_session("session", "run")

    async def asyncTearDown(self):
        self.db_patch.stop()
        StreamHub.remove_session("session")
        await self.engine.dispose()
        self.tmp.cleanup()

    async def test_settings_roundtrip_masks_key_and_does_not_forward_it_to_new_host(self):
        app = create_app()

        async def database():
            async with self.factory() as db:
                yield db
                await db.commit()

        app.dependency_overrides[get_db] = database
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            payload = {"api_key": "secret-test", "deepseek_enabled": True}
            response = await client.put("/api/research/settings", json=payload)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn("secret-test", response.text)
            saved = (await client.get("/api/research/settings")).json()
            self.assertTrue(saved["has_api_key"])
            payload.pop("api_key")
            payload["api_base"] = "https://another.example/v4"
            response = await client.put("/api/research/settings", json=payload)
            self.assertEqual(response.status_code, 422)
            self.assertEqual((await client.get("/api/research/settings")).json(), saved)

    async def test_two_models_research_independently_and_persist_sources_and_events(self):
        calls = []

        async def search(connection, query):
            calls.append(query)
            return [WebResult(title=query, url="https://example.com/" + query, excerpt="Evidence for " + query)]

        researcher = IndependentResearch(self.factory, search)
        config = search_profile([])
        clients = [SimpleNamespace(create=AsyncMock(return_value=SimpleNamespace(content=json.dumps({"queries": [q]}))))
                   for q in ("cost", "risks")]
        contexts = await asyncio.gather(*[
            researcher.collect(run_id="run", session_id="session", model_id=f"m{index}", model_name=f"Model {index}",
                               client=client, question="Should I choose this plan?", config=config, token=CancellationToken())
            for index, client in enumerate(clients)
        ])
        self.assertCountEqual(calls, ["cost", "risks"])
        self.assertEqual(contexts[0].sources[0]["model_id"], "m0")
        self.assertEqual(contexts[1].sources[0]["title"], "risks")
        for client in clients:
            actual_input = str(client.create.await_args.args)
            self.assertNotIn("Evidence for", actual_input)
        async with self.factory() as db:
            self.assertEqual(len((await db.scalars(select(EvidenceItem))).all()), 2)
            traces = (await db.scalars(select(SearchTrace))).all()
            self.assertTrue(all(trace.status == "complete" for trace in traces))
            events = (await db.scalars(select(RunEvent).order_by(RunEvent.sequence))).all()
            self.assertEqual([event.sequence for event in events], list(range(1, len(events) + 1)))
        await StreamHub.put("session", {"type": "done", "status": "done"}, run_id="run")
        StreamHub.close_session("session", run_id="run")
        one, two = await asyncio.gather(
            self._read_events(), self._read_events())
        self.assertEqual(one, two)
        self.assertEqual(sum(event["type"] == "search" for event in one), 4)
        cursor = one[-2]["event_id"]
        replay = [event async for event in stream_events("session", cursor)]
        self.assertEqual([event["type"] for event in replay], ["done"])

    async def _read_events(self):
        return [event async for event in stream_events("session")]

    async def test_real_discussion_agents_use_independent_sources_and_full_review_question(self):
        class CapturingClient(ReplayChatCompletionClient):
            def __init__(self, query):
                super().__init__([json.dumps({"queries": [query]}), "proposal", "review", "aggregation"])
                self.inputs = []

            async def create_stream(self, messages, **kwargs):
                self.inputs.append(list(messages))
                text = "\n".join(message.content for message in messages if isinstance(message.content, str))
                citation = re.search(r'"id": "(W[a-f0-9]{12})"', text)
                answer = "Independent evidence supports this claim" + (f" [{citation.group(1)}]" if citation else "")
                self.chat_completions[self._current_index] = answer
                async for chunk in super().create_stream(messages, **kwargs):
                    yield chunk

        async with self.factory() as db:
            db.add(ModelProvider(id="provider", name="Mock", api_base="https://example.com"))
            await db.flush()
            for model_id in ("a", "b"):
                db.add(ModelConfig(id=model_id, name=model_id.upper(), provider_id="provider", model_name=model_id,
                                   api_key="test", is_chief_judge=model_id == "a", context_window=32000))
            session = await db.get(Session, "session")
            session.model_ids = ["a", "b"]
            session.chief_judge_id = "a"
            run = await db.get(ResearchRun, "run")
            run.options = {"web_search": True, "model_ids": ["a", "b"]}
            db.add(SessionMessage(session_id="session", type="user", content="Do not exceed 100 units.", round=1))
            await db.commit()
        clients = []

        def make_client(model):
            client = CapturingClient("cost" if model.id == "a" else "risk")
            clients.append(client)
            return client

        async def mock_search(connection, query):
            return [WebResult(title=query, url=f"https://example.com/{query}", excerpt=f"Exclusive {query} fact.")]

        from app.services.discussion.debate_service import DiscussionService
        from app.services.web_search.research import IndependentResearch as RealResearch
        with patch("app.services.discussion.debate_service.create_model_client", side_effect=make_client), \
             patch("app.services.discussion.debate_service.IndependentResearch", side_effect=lambda factory: RealResearch(factory, mock_search)):
            async with self.factory() as db:
                from app.repositories.models import get_model_config
                from app.services.discussion.runtime_config import RuntimeConfig
                runtime = RuntimeConfig.capture([await get_model_config(db, mid) for mid in ("a", "b")],
                                                await get_search_settings(db), "a")
                service = DiscussionService(db, "run", True, runtime)
                status = await service.run_discussion("session", "Do not exceed 100 units.", current_round=1)
                await service.close()
        self.assertEqual(status, "done")
        a_proposal = str(clients[0].inputs[0])
        b_proposal = str(clients[1].inputs[0])
        self.assertIn("Exclusive cost fact", a_proposal)
        self.assertNotIn("Exclusive risk fact", a_proposal)
        self.assertIn("Exclusive risk fact", b_proposal)
        self.assertNotIn("Exclusive cost fact", b_proposal)
        self.assertEqual(len(clients), 2)
        for index, client in enumerate(clients, 1):
            system = client.inputs[0][0].content
            self.assertIn(f"席位 P{index}", system)
            self.assertIn("独立回答", system)
            self.assertNotIn(f"P{3 - index}", system)
        for client in clients[:2]:
            review = str(client.inputs[1])
            self.assertIn("Do not exceed 100 units.", review)
            self.assertIn("Exclusive cost fact", review)
            self.assertIn("Exclusive risk fact", review)
        self.assertIn("审阅 P2", clients[0].inputs[1][0].content)
        self.assertIn("审阅 P1", clients[1].inputs[1][0].content)
        self.assertEqual([len(item.inputs) for item in clients], [3, 2])
        async with self.factory() as db:
            answers = (await db.scalars(select(SessionMessage).where(SessionMessage.type == "ai"))).all()
            self.assertEqual(len(answers), 5)
            self.assertTrue(all(answer.metadata_["status"] == "complete" for answer in answers))
            self.assertTrue(all(answer.metadata_["citation_ids"] for answer in answers))
            self.assertTrue(all("https://example.com/" in answer.content for answer in answers))

    async def test_failed_search_is_persisted_without_fake_evidence(self):
        async def failed(connection, query):
            raise SearchError("搜索超时")
        config = search_profile([])
        client = SimpleNamespace(create=AsyncMock(return_value=SimpleNamespace(content='{"queries":["fact"]}')))
        result = await IndependentResearch(self.factory, failed).collect(
            run_id="run", session_id="session", model_id="m", model_name="M", client=client,
            question="fact?", config=config, token=CancellationToken())
        self.assertEqual(result.sources, [])
        self.assertTrue(result.warning)
        async with self.factory() as db:
            traces = (await db.scalars(select(SearchTrace))).all()
            self.assertCountEqual([t.provider for t in traces], PUBLIC_ENDPOINTS)
            self.assertTrue(all(trace.status == "failed" for trace in traces))
            self.assertEqual((await db.scalars(select(EvidenceItem))).all(), [])


if __name__ == "__main__":
    unittest.main()
