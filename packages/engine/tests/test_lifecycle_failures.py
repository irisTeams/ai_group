"""Failures are evidence gaps or failed stages, never successful peer answers."""
import json
import unittest
from unittest.mock import patch

from autogen_core.models import CreateResult, RequestUsage
from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy import select

from app.models.orm import Session, SessionMessage
from app.models.research import ResearchRun, RunEvent, SearchTrace
from app.models.web_search import PUBLIC_ENDPOINTS, WebResult
from app.services.web_search.research import IndependentResearch
from tests import test_lifecycle_matrix as fixtures


class LifecycleFailureTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.LifecycleMatrixTests.asyncSetUp
    asyncTearDown = fixtures.LifecycleMatrixTests.asyncTearDown
    start = fixtures.LifecycleMatrixTests.start

    async def scenario(self, stage, all_models=False):
        captured, clients = [], []

        def fails(kind, model):
            return kind == stage and (all_models or model == "one")

        class Client(ReplayChatCompletionClient):
            def __init__(self, model):
                super().__init__(["unused"])
                self.model_id, self.closed = model.id, False
                clients.append(self)

            async def close(self):
                self.closed = True

            async def create(self, messages, **kwargs):
                captured.append(("search_plan", self.model_id, str(messages)))
                if fails("search_plan", self.model_id):
                    raise RuntimeError("UPSTREAM-PRIVATE-DETAIL")
                return CreateResult(content=json.dumps({"queries": ["official " + self.model_id]}),
                    finish_reason="stop", cached=False, usage=RequestUsage(prompt_tokens=12, completion_tokens=8))

            async def create_stream(self, messages, **kwargs):
                system = messages[0].content
                kind = "proposal" if "「提案层」" in system else "review" if "「辩论层」" in system else "aggregation"
                captured.append((kind, self.model_id, str(messages)))
                if fails(kind, self.model_id):
                    yield "UNTRUSTED-PARTIAL"
                    raise RuntimeError("UPSTREAM-PRIVATE-DETAIL")
                content = "暂缓购买，先核实课程费用。" if kind != "review" else "没有关键质疑。"
                yield content
                yield CreateResult(content=content, finish_reason="stop", cached=False,
                                   usage=RequestUsage(prompt_tokens=40, completion_tokens=12))

        async def search(connection, query):
            if fails("web_search", query.split()[-1]):
                raise RuntimeError("UPSTREAM-PRIVATE-DETAIL")
            return [WebResult(title="Fixture evidence", url="https://example.com/course", excerpt="Synthetic fees.")]

        receipt, tasks = await self.start(mode="discussion", web_search=True)
        with patch("app.services.discussion.debate_service.create_model_client", side_effect=Client), \
             patch("app.services.discussion.debate_service.IndependentResearch",
                   side_effect=lambda factory: IndependentResearch(factory, search)):
            await tasks()
        async with self.factory() as db:
            run = await db.get(ResearchRun, receipt["run_id"])
            messages = list((await db.scalars(select(SessionMessage).where(
                SessionMessage.session_id == "session", SessionMessage.round == run.round,
                SessionMessage.type == "ai"))).all())
            events = [item.payload for item in (await db.scalars(select(RunEvent).where(
                RunEvent.run_id == run.id).order_by(RunEvent.sequence))).all()]
            traces = list((await db.scalars(select(SearchTrace).where(SearchTrace.run_id == run.id))).all())
            self.assertFalse((await db.get(Session, "session")).is_discussing)
        expected = "failed" if stage == "aggregation" or all_models else "partial"
        self.assertEqual(run.status, expected)
        self.assertEqual(events[-1]["status"], expected)
        self.assertEqual(sum(event["type"] in ("done", "cancel") for event in events), 1)
        self.assertTrue(all(client.closed for client in clients))
        self.assertNotIn("UPSTREAM-PRIVATE-DETAIL", str(events) + str([message.content for message in messages]))
        self.assertFalse(any(message.metadata_["status"] == "streaming" for message in messages))
        if stage in ("search_plan", "web_search"):
            succeeded = [trace for trace in traces if trace.model_id == "two"]
            self.assertEqual([(trace.status, trace.result_count) for trace in succeeded], [("complete", 1)])
            self.assertIn(succeeded[0].provider, PUBLIC_ENDPOINTS)
            failed = [trace for trace in traces if trace.model_id == "one"]
            self.assertCountEqual([trace.provider for trace in failed],
                                  ["none"] if stage == "search_plan" else list(PUBLIC_ENDPOINTS))
            self.assertTrue(all(trace.status == "failed" and trace.result_count == 0 for trace in failed))
            first_proposal = next(text for kind, model, text in captured if kind == "proposal" and model == "one")
            self.assertIn("核实", first_proposal)
            self.assertIn("本次没有可用的外部证据", first_proposal)
            gap = "P1未执行联网搜索" if stage == "search_plan" else "P1未取得可用网页证据"
            for phase, model, content in captured:
                if phase in ("review", "aggregation") or phase == "proposal" and model == "one":
                    self.assertIn(gap, content)
                else:
                    self.assertNotIn(gap, content)
                self.assertNotIn("UPSTREAM-PRIVATE-DETAIL", content)
        else:
            failed = [message for message in messages if message.metadata_["status"] == "failed"]
            self.assertEqual(len(failed), 2 if all_models else 1)
            self.assertTrue(all(message.content == "UNTRUSTED-PARTIAL" for message in failed))
            for kind, _, content in captured:
                if kind in ("review", "aggregation"):
                    self.assertNotIn("UNTRUSTED-PARTIAL", content)
            if stage != "aggregation" and not all_models:
                aggregation = next(text for kind, _, text in captured if kind == "aggregation")
                self.assertIn("不得描述为全体达成共识", aggregation)
            if all_models:
                self.assertFalse(any(kind in ("review", "aggregation") for kind, _, _ in captured))

    async def test_stage_failures_preserve_gaps_and_do_not_fake_consensus(self):
        for stage in ("search_plan", "web_search", "proposal", "review", "aggregation"):
            with self.subTest(stage=stage):
                await self.scenario(stage)

    async def test_all_proposals_failing_prevents_review_and_aggregation(self):
        await self.scenario("proposal", all_models=True)
