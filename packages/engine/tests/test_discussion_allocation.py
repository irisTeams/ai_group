"""Multi-participant fairness, bounded repair and retained evidence contracts."""
import asyncio
import json
import re
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from autogen_core import CancellationToken
from autogen_core.models import CreateResult, RequestUsage, UserMessage
from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy import select

from app.models.orm import ModelConfig, Session, SessionMessage
from app.models.research import ResearchRun
from app.models.run_budget import BudgetLimits, BudgetSettings, RunUsage
from app.models.web_search import WebResult
from app.repositories.search_settings import search_profile
from app.services.discussion.budget import BudgetExceeded, stage_plan, usage_summary
from app.services.discussion.context import count_tokens, local_encoder
from app.services.discussion.input_context import fit_input
from app.services.discussion.model_response import EmptyModelResponse, IncompleteStream
from app.services.web_search.research import IndependentResearch, SearchPlanError, parse_queries
from tests import test_budgets as fixtures


def result(content="ok", incoming=500, outgoing=300):
    return CreateResult(content=content, finish_reason="stop", cached=False,
                        usage=RequestUsage(prompt_tokens=incoming, completion_tokens=outgoing))


class AllocationTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.BudgetTests.asyncSetUp
    asyncTearDown = fixtures.BudgetTests.asyncTearDown
    ledger = fixtures.BudgetTests.ledger
    rows = fixtures.BudgetTests.rows
    start = fixtures.BudgetTests.start

    async def test_six_parallel_participants_keep_review_and_aggregation_slots(self):
        limits = BudgetLimits()
        ledger = await self.ledger(stages=stage_plan(limits, 6, True, 0), core_model_calls=19)
        for phase, incoming, outgoing in (("search_plan", 500, 3000), ("proposal", 4000, 4000), ("review", 4500, 4000)):
            reservations = await asyncio.gather(*[
                ledger.reserve(str(index), phase, input_estimate=incoming, output_limit=outgoing) for index in range(6)])
            self.assertEqual(len(reservations), 6)
            self.assertTrue(all(limit == outgoing for _, limit in reservations))
            for call_id, _ in reservations:
                await ledger.settle(call_id, "complete", time.monotonic(), result(incoming=incoming, outgoing=outgoing))
            ledger.closed_stages.add(phase)
        self.assertGreaterEqual(await ledger.allowance("0", "aggregation"), 35000)
        call_id, limit = await ledger.reserve("0", "aggregation", input_estimate=22000, output_limit=8192)
        self.assertEqual(limit, 8192)
        self.assertLessEqual(usage_summary(await self.rows(ledger), ledger.limits)["accounted_tokens"], 200000)

    async def test_retry_cannot_take_future_core_call(self):
        ledger = await self.ledger(max_model_calls=3, core_model_calls=3)
        call_id, _ = await ledger.reserve("one", "search_plan", input_estimate=300, output_limit=1000)
        await ledger.settle(call_id, "complete", time.monotonic(), result())
        with self.assertRaises(BudgetExceeded):
            await ledger.reserve("one", "search_plan", input_estimate=300, output_limit=1000)
        await ledger.reserve("one", "proposal", input_estimate=300, output_limit=1000)
        await ledger.reserve("one", "aggregation", input_estimate=300, output_limit=1000)

    async def test_configured_output_reaches_client_and_empty_reply_usage_is_failed(self):
        ledger = await self.ledger(max_output_tokens=16384)
        raw = SimpleNamespace(create=AsyncMock(return_value=result()))
        await ledger.wrap(raw, "one", "chat", 131072).create([UserMessage(content="fixture", source="user")])
        self.assertEqual(raw.create.await_args.kwargs["extra_create_args"]["max_tokens"], 16384)
        raw.create.return_value = result("")
        with self.assertRaises(EmptyModelResponse):
            await ledger.wrap(raw, "one", "chat", 131072).create([UserMessage(content="fixture", source="user")])
        failed = [row for row in await self.rows(ledger) if row.status == "failed"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0].output_tokens, 300)
        self.assertIn("空正文", failed[0].reason)

    async def test_missing_final_result_is_not_success(self):
        ledger = await self.ledger()
        async def stream(*args, **kwargs):
            yield "partial body"
        raw = SimpleNamespace(create_stream=stream)
        with self.assertRaises(IncompleteStream):
            _ = [part async for part in ledger.wrap(raw, "one", "chat", 131072).create_stream(
                [UserMessage(content="fixture", source="user")])]
        self.assertEqual((await self.rows(ledger))[0].status, "failed")

    async def test_mandatory_question_can_reduce_output_share_without_being_dropped(self):
        total = 40000 if local_encoder() else 80000
        async with self.factory() as db:
            db.add(BudgetSettings(id="default", max_total_tokens=total))
            await db.commit()
        question = ("MANDATORY-CONSTRAINT " * 350).strip()
        receipt, tasks = await self.start(mode="discussion", question=question, max_response_models=0)
        captured = []
        class Client(ReplayChatCompletionClient):
            def __init__(self, model):
                super().__init__(["complete answer"] * 4)
            async def create_stream(self, messages, **kwargs):
                captured.append(("\n".join(m.content for m in messages), kwargs["extra_create_args"]["max_tokens"]))
                yield result("complete answer", 2400, 10)
        with patch("app.services.discussion.debate_service.create_model_client", side_effect=Client):
            await asyncio.wait_for(tasks(), 40)
        async with self.factory() as db:
            run = await db.get(ResearchRun, receipt["run_id"])
            rows = list((await db.scalars(select(RunUsage).where(RunUsage.run_id == run.id))).all())
        self.assertEqual(run.status, "done", [(r.phase, r.reason) for r in rows])
        self.assertEqual(len(captured), 5)
        self.assertTrue(all(question in prompt for prompt, _ in captured))
        self.assertLess(captured[0][1], int(total * .35 / 2 * .45))

    async def test_invalid_search_plan_gets_only_one_budgeted_format_repair(self):
        ledger = await self.ledger()
        planner = SimpleNamespace(create=AsyncMock(side_effect=[result("not json"), result('说明：{"queries":["official guide"]}')]))
        search = AsyncMock(return_value=[WebResult(title="Guide", url="https://example.org/guide", excerpt="Guide")])
        config = search_profile([])
        await IndependentResearch(self.factory, search).collect(run_id=ledger.run_id, session_id="session",
            model_id="one", model_name="one", client=planner, question="fixture", config=config,
            token=CancellationToken(), budget=ledger)
        self.assertEqual(planner.create.await_count, 2)
        self.assertEqual(search.await_count, 1)
        self.assertEqual(len([row for row in await self.rows(ledger) if row.phase == "search_plan"]), 2)
        self.assertNotIn("not json", str(planner.create.await_args))

    async def test_six_long_proposals_complete_all_reviews_with_real_agents(self):
        ids = ["one", "two", "three", "four", "five", "six"]
        async with self.factory() as db:
            db.add(BudgetSettings(id='default', enforce_limits=True, max_total_tokens=200000))
            for name in ids[2:]:
                db.add(ModelConfig(id=name, name=name, model_name=name, provider_id="provider",
                                   api_key="fixture", context_window=131072))
            (await db.get(Session, "session")).model_ids = ids
            await db.commit()
        receipt, tasks = await self.start(mode="discussion", question="CONSTRAINT-4173 must survive.", max_response_models=0)
        captured = []
        class Client(ReplayChatCompletionClient):
            def __init__(self, model):
                super().__init__(["unused"])
                self.model = model.id

            async def create_stream(self, messages, **kwargs):
                system = messages[0].content
                text = "\n".join(item.content for item in messages)
                kind = "proposal" if "「提案层」" in system else "review" if "「辩论层」" in system else "aggregation"
                reply = (f"{self.model} unique head. " + "Long relevant technical detail. " * 1500
                         + f" {self.model} unique tail.") if kind == "proposal" else "Bounded useful review." * 40
                incoming = count_tokens(json.dumps([item.model_dump(mode="json") for item in messages]))
                captured.append((kind, self.model, text, incoming, kwargs["extra_create_args"]["max_tokens"]))
                yield reply
                yield result(reply, incoming, min(count_tokens(reply), kwargs["extra_create_args"]["max_tokens"]))
        with patch("app.services.discussion.debate_service.create_model_client", side_effect=Client):
            await asyncio.wait_for(tasks(), 90)
        async with self.factory() as db:
            run = await db.get(ResearchRun, receipt["run_id"])
            usage = list((await db.scalars(select(RunUsage).where(RunUsage.run_id == run.id))).all())
            answers = list((await db.scalars(select(SessionMessage).where(SessionMessage.type == "ai"))).all())
        self.assertEqual(run.status, "done", [(row.phase, row.reason) for row in usage if row.status != "complete"])
        self.assertEqual(len([call for call in captured if call[0] == "review"]), 6)
        self.assertEqual(len([call for call in captured if call[0] == "aggregation"]), 1)
        self.assertTrue(all("CONSTRAINT-4173" in call[2] for call in captured))
        self.assertTrue(any(answer.metadata_["context"]["compressed_discussion_sections"] > 0 for answer in answers))
        for call in captured:
            if call[0] == "review":
                self.assertTrue(all(name + " unique head" in call[2] for name in ids))
        self.assertLessEqual(usage_summary(usage, run.options["budget"])["accounted_tokens"], 200000)


class InputAndPlanTests(unittest.TestCase):
    def test_compaction_keeps_constraints_all_peers_and_ranked_evidence(self):
        sources = [{"id": "D" + f"{i:012x}", "title": "Evidence", "excerpt": "关键依据。" * 200} for i in range(35)]
        text, _, selected, stats = fit_input(context_window=131072, system_prompt="Follow constraints",
            question="预算 4173，不得删去此约束。", history=[], sources=sources, max_input_tokens=6000,
            reserved_output_tokens=8192, discussion_sections=[f"MODEL-{i}\n" + "讨论资料。" * 3000 for i in range(6)])
        self.assertIn("预算 4173，不得删去此约束。", text)
        self.assertTrue(all(f"MODEL-{i}" in text for i in range(6)))
        self.assertTrue(selected)
        self.assertEqual(selected[0]["id"], sources[0]["id"])
        self.assertEqual(stats["compressed_discussion_sections"], 6)
        self.assertLessEqual(stats["estimated_input_tokens"], 6000)
        self.assertEqual(stats["reserved_output_tokens"], 8192)

    def test_plan_parser_accepts_complete_json_but_never_prose_as_search(self):
        for text in ('```json\n{"queries":["官方 文档"]}\n```', '检索计划：{"queries":["官方 文档"]}', '["官方 文档"]'):
            self.assertEqual(parse_queries(text, 1), ["官方 文档"])
        for text in ('not json', '{"queries":["incomplete"]', '{"queries":[]}', None):
            with self.assertRaises(SearchPlanError):
                parse_queries(text, 1)
