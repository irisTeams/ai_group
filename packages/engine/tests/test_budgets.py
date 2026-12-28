"""Budget enforcement against concurrent calls, failures, restarts and real orchestration."""
import asyncio
import json
import time
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from autogen_core import CancellationToken
from autogen_core.models import CreateResult, RequestUsage, UserMessage
from autogen_ext.models.replay import ReplayChatCompletionClient
from fastapi import HTTPException
from sqlalchemy import select

from app.models.orm import SessionMessage
from app.models.research import ResearchRun
from app.models.run_budget import BudgetLimits, BudgetSettings, RunUsage
from app.models.web_search import WebResult
from app.repositories.research import session_research
from app.repositories.search_settings import search_profile
from app.services.discussion.budget import BudgetExceeded, RunBudget, usage_summary
from app.services.discussion.runs import recover_interrupted_runs
from app.services.discussion.stream_hub import StreamHub
from app.services.sessions.titles import SessionTitleTasks
from app.services.web_search.research import IndependentResearch
from tests import test_runs as fixtures


class BudgetTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.RunReliabilityTests.asyncSetUp
    asyncTearDown = fixtures.RunReliabilityTests.asyncTearDown
    start = fixtures.RunReliabilityTests.start

    async def ledger(self, **limits):
        options = {"model_ids": ["one", "two"], "budget": {
            **BudgetLimits(enforce_limits=True).model_dump(), "core_model_calls": 0, "aggregation_reserve_tokens": 0, **limits}}
        async with self.factory() as db:
            run = ResearchRun(session_id="session", question="synthetic budget fixture", round=1,
                              status="running", options=options)
            db.add(run)
            await db.commit()
        StreamHub.reset_session("session", run.id)
        return RunBudget(self.factory, run.id, options)

    async def rows(self, ledger):
        async with self.factory() as db:
            return list((await db.scalars(select(RunUsage).where(RunUsage.run_id == ledger.run_id))).all())

    async def test_unlimited_mode_meters_but_does_not_apply_round_caps(self):
        self.assertFalse(BudgetLimits().enforce_limits)
        ledger = await self.ledger(enforce_limits=False, max_total_tokens=2000, max_model_calls=1, max_search_calls=0)
        self.assertIsNone(await ledger.allowance('one', 'proposal'))
        for phase in ('file_reading', 'proposal', 'review', 'aggregation'):
            await ledger.reserve('one', phase, input_estimate=40000, output_limit=16384)
        await ledger.reserve('one', 'web_search', kind='search')
        stats = usage_summary(await self.rows(ledger), ledger.limits)
        self.assertEqual(stats['model_calls'], 4)
        self.assertEqual(stats['search_calls'], 1)
        self.assertGreater(stats['accounted_tokens'], 200000)
        self.assertEqual(stats['overrun_tokens'], 0)
        self.assertEqual(stats['blocked_calls'], 0)
        async with self.factory() as db:
            run = await db.get(ResearchRun, ledger.run_id)
            run.status = 'cancelled'
            await db.commit()
        with self.assertRaises(asyncio.CancelledError):
            await ledger.reserve('one', 'file_reading', input_estimate=100, output_limit=1000)

    async def test_parallel_wrappers_cannot_both_spend_the_last_token_reservation(self):
        ledger = await self.ledger(max_model_calls=2, max_total_tokens=2000)
        other = RunBudget(self.factory, ledger.run_id, {"budget": ledger.limits})
        results = await asyncio.gather(
            ledger.reserve("one", "proposal", input_estimate=1100, output_limit=700),
            other.reserve("two", "proposal", input_estimate=1100, output_limit=700), return_exceptions=True)
        self.assertEqual(sum(isinstance(item, BudgetExceeded) for item in results), 1)
        stats = usage_summary(await self.rows(ledger), ledger.limits)
        self.assertEqual(stats["model_calls"], 1)
        self.assertEqual(stats["accounted_tokens"], 1800)
        self.assertEqual(stats["blocked_calls"], 1)

    async def test_call_cap_is_independent_of_small_reported_token_usage(self):
        ledger = await self.ledger(max_model_calls=1)
        result = CreateResult(content="ok", finish_reason="stop", cached=False,
                              usage=RequestUsage(prompt_tokens=1, completion_tokens=1))
        raw = SimpleNamespace(create=AsyncMock(return_value=result))
        client = ledger.wrap(raw, "one", "chat", 32768)
        await client.create([UserMessage(content="hello", source="user")])
        with self.assertRaises(BudgetExceeded):
            await client.create([UserMessage(content="another call", source="user")])
        self.assertEqual(raw.create.await_count, 1)

    async def test_final_and_core_reserves_prevent_auxiliary_calls_from_spending_them(self):
        ledger = await self.ledger(max_total_tokens=3000, aggregation_reserve_tokens=1000,
                                   max_model_calls=3, core_model_calls=3)
        with self.assertRaises(BudgetExceeded):
            await ledger.reserve("one", "session_title", input_estimate=200, output_limit=128)
        await ledger.reserve("one", "proposal", input_estimate=1000, output_limit=1000)
        with self.assertRaises(BudgetExceeded):
            await ledger.reserve("two", "review", input_estimate=200, output_limit=128)
        call_id, limit = await ledger.reserve("one", "aggregation", input_estimate=400, output_limit=900)
        self.assertEqual(limit, 600)
        self.assertTrue(call_id)
        self.assertEqual(usage_summary(await self.rows(ledger), ledger.limits)["accounted_tokens"], 3000)

    async def test_reported_and_unknown_usage_survive_reload_without_fake_zero(self):
        ledger = await self.ledger(max_output_tokens=256)
        result = CreateResult(content="ok", finish_reason="stop", cached=False,
                              usage=RequestUsage(prompt_tokens=51, completion_tokens=27))
        raw = SimpleNamespace(create=AsyncMock(side_effect=[result, RuntimeError("upstream failed")]))
        client = ledger.wrap(raw, "one", "chat", 32768)
        messages = [UserMessage(content="synthetic input", source="user")]
        await client.create(messages, extra_create_args={"max_tokens": 1000})
        self.assertEqual(raw.create.call_args.kwargs["extra_create_args"]["max_tokens"], 256)
        with self.assertRaises(RuntimeError):
            await client.create(messages)
        await self.engine.dispose()
        async with self.factory() as db:
            snapshot = await session_research(db, "session")
        usage = snapshot["runs"][0]["stats"]["usage"]
        self.assertEqual((usage["reported_input_tokens"], usage["reported_output_tokens"]), (51, 27))
        self.assertEqual(usage["unreported_model_calls"], 1)
        self.assertGreater(usage["accounted_tokens"], 78)
        failed = next(item for item in usage["calls"] if item["status"] == "failed")
        self.assertIsNone(failed["input_tokens"])
        self.assertGreater(failed["reserved_tokens"], 0)
        self.assertNotIn("synthetic input", json.dumps(snapshot))

    async def test_search_allowances_are_split_before_parallel_model_research(self):
        ledger = await self.ledger(max_search_calls=3)
        calls = []
        async def search(connection, query):
            calls.append(query)
            return [WebResult(title=query, url="https://example.com/" + query, excerpt="A documented fact.")]
        config = replace(search_profile([]), max_queries_per_model=4)
        async def research(model_id):
            raw = SimpleNamespace(create=AsyncMock(return_value=CreateResult(
                content=json.dumps({"queries": [f"{model_id}-{index}" for index in range(4)]}),
                finish_reason="stop", cached=False, usage=RequestUsage(prompt_tokens=50, completion_tokens=40))))
            return await IndependentResearch(self.factory, search).collect(run_id=ledger.run_id,
                session_id="session", model_id=model_id, model_name=model_id, client=raw,
                question="Find evidence", config=config, token=CancellationToken(), budget=ledger)
        contexts = await asyncio.gather(research("one"), research("two"))
        self.assertEqual([len(item.searches) for item in contexts], [2, 1])
        self.assertCountEqual(calls, ["one-0", "one-1", "two-0"])
        self.assertEqual(usage_summary(await self.rows(ledger), ledger.limits)["search_calls"], 3)
        with self.assertRaises(BudgetExceeded):
            await ledger.reserve("one", "web_search", kind="search")

    async def test_transient_settlement_error_retries_only_statistics(self):
        ledger = await self.ledger()
        result = CreateResult(content="ok", finish_reason="stop", cached=False,
                              usage=RequestUsage(prompt_tokens=51, completion_tokens=27))
        raw = SimpleNamespace(create=AsyncMock(return_value=result))
        original = ledger.settle
        attempts = 0
        async def flaky(*args):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("temporary storage failure")
            await original(*args)
        with patch.object(ledger, "settle", side_effect=flaky):
            await ledger.wrap(raw, "one", "chat", 32768).create([UserMessage(content="hello", source="user")])
        self.assertEqual(raw.create.await_count, 1)
        self.assertEqual(usage_summary(await self.rows(ledger), ledger.limits)["reported_input_tokens"], 51)

    async def test_cancelled_and_restart_interrupted_calls_keep_unknown_reservations(self):
        ledger = await self.ledger()
        entered = asyncio.Event()
        async def wait_forever(*args, **kwargs):
            entered.set()
            await asyncio.Future()
        raw = SimpleNamespace(create=wait_forever)
        task = asyncio.create_task(ledger.wrap(raw, "one", "chat", 32768).create([UserMessage(content="hello", source="user")]))
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await ledger.reserve("two", "proposal", input_estimate=200, output_limit=500)
        async with self.factory() as db:
            await recover_interrupted_runs(db)
        rows = await self.rows(ledger)
        self.assertEqual({item.status for item in rows}, {"cancelled", "interrupted"})
        self.assertTrue(all(item.input_tokens is None for item in rows))
        self.assertGreater(usage_summary(rows, ledger.limits)["accounted_tokens"], 700)

    async def test_overreported_usage_blocks_subsequent_calls(self):
        ledger = await self.ledger(max_total_tokens=2000)
        call_id, _ = await ledger.reserve("one", "chat", input_estimate=200, output_limit=500)
        await ledger.settle(call_id, "complete", time.monotonic(), CreateResult(content="ok", finish_reason="stop",
            cached=False, usage=RequestUsage(prompt_tokens=2500, completion_tokens=100)))
        with self.assertRaises(BudgetExceeded):
            await ledger.reserve("two", "chat", input_estimate=50, output_limit=128)
        self.assertEqual(usage_summary(await self.rows(ledger), ledger.limits)["overrun_tokens"], 600)

    async def test_cancellation_during_reservation_does_not_dispatch_or_leave_running_usage(self):
        ledger = await self.ledger()
        result = CreateResult(content="too late", finish_reason="stop", cached=False,
                              usage=RequestUsage(prompt_tokens=5, completion_tokens=3))
        for streaming in (False, True):
            with self.subTest(streaming=streaming):
                token = CancellationToken()
                entered, release = asyncio.Event(), asyncio.Event()
                original = ledger.reserve
                async def delayed(*args, **kwargs):
                    reservation = await original(*args, **kwargs)
                    entered.set()
                    await release.wait()
                    return reservation
                stream_calls = []
                async def upstream_stream(*args, **kwargs):
                    stream_calls.append(True)
                    yield result
                raw = SimpleNamespace(create=AsyncMock(return_value=result), create_stream=upstream_stream)
                client = ledger.wrap(raw, "one", "chat", 32768)
                async def invoke():
                    messages = [UserMessage(content="cancel while waiting", source="user")]
                    if streaming:
                        return [item async for item in client.create_stream(messages, cancellation_token=token)]
                    return await client.create(messages, cancellation_token=token)
                with patch.object(ledger, "reserve", side_effect=delayed):
                    task = asyncio.create_task(invoke())
                    await asyncio.wait_for(entered.wait(), 2)
                    token.cancel()
                    release.set()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                raw.create.assert_not_awaited()
                self.assertEqual(stream_calls, [])
        rows = await self.rows(ledger)
        self.assertTrue(all(row.status == "cancelled" for row in rows))

    async def test_late_upstream_result_is_not_returned_after_cancellation(self):
        ledger = await self.ledger()
        token = CancellationToken()
        result = CreateResult(content="late answer", finish_reason="stop", cached=False,
                              usage=RequestUsage(prompt_tokens=5, completion_tokens=3))
        async def late(*args, **kwargs):
            token.cancel()
            return result
        raw = SimpleNamespace(create=late)
        with self.assertRaises(asyncio.CancelledError):
            await ledger.wrap(raw, "one", "chat", 32768).create(
                [UserMessage(content="stop", source="user")], cancellation_token=token)
        rows = await self.rows(ledger)
        self.assertEqual(rows[0].status, "cancelled")
        self.assertEqual((rows[0].input_tokens, rows[0].output_tokens), (5, 3))

    async def test_cancellation_during_search_reservation_never_calls_search_provider(self):
        ledger = await self.ledger()
        token = CancellationToken()
        original = ledger.reserve
        async def cancelled_reservation(*args, **kwargs):
            value = await original(*args, **kwargs)
            if kwargs.get("kind") == "search":
                token.cancel()
            return value
        planner = SimpleNamespace(create=AsyncMock(return_value=CreateResult(
            content='{"queries":["official source"]}', finish_reason="stop", cached=False,
            usage=RequestUsage(prompt_tokens=5, completion_tokens=3))))
        provider = AsyncMock(return_value=[])
        config = search_profile([])
        with patch.object(ledger, "reserve", side_effect=cancelled_reservation):
            with self.assertRaises(asyncio.CancelledError):
                await IndependentResearch(self.factory, provider).collect(run_id=ledger.run_id,
                    session_id="session", model_id="one", model_name="one", client=planner,
                    question="Find evidence", config=config, token=token, budget=ledger)
        provider.assert_not_awaited()
        async with self.factory() as db:
            snapshot = await session_research(db, "session")
        self.assertEqual(snapshot["searches"][0]["status"], "cancelled")
        self.assertEqual(snapshot["searches"][0]["provider"], "none")
        self.assertEqual(snapshot["sources"], [])
        stats = usage_summary(await self.rows(ledger), ledger.limits)
        self.assertEqual(stats["search_calls"], 0)
        self.assertEqual(stats["running_calls"], 0)

    async def test_stopped_query_plans_do_not_dispatch_search_even_when_json_is_valid(self):
        ledger = await self.ledger()
        provider = AsyncMock(return_value=[])
        config = search_profile([])
        for reason in ("length", "content_filter"):
            planner = SimpleNamespace(create=AsyncMock(return_value=CreateResult(
                content='{"queries":["official source"]}', finish_reason=reason, cached=False,
                usage=RequestUsage(prompt_tokens=5, completion_tokens=3))))
            context = await IndependentResearch(self.factory, provider).collect(run_id=ledger.run_id,
                session_id="session", model_id="one", model_name="one", client=planner,
                question="Find evidence", config=config, token=CancellationToken(), budget=ledger)
            self.assertTrue(context.warning)
            self.assertEqual(context.sources, [])
            planner.create.assert_awaited_once()
        provider.assert_not_awaited()
        rows = await self.rows(ledger)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row.status == "failed" and row.reason and row.input_tokens == 5
                            and row.output_tokens == 3 for row in rows))

    async def test_stalled_usage_broadcast_does_not_block_or_repeat_model(self):
        ledger = await self.ledger()
        result = CreateResult(content="answer", finish_reason="stop", cached=False,
                              usage=RequestUsage(prompt_tokens=9, completion_tokens=4))
        raw = SimpleNamespace(create=AsyncMock(return_value=result))
        async def stalled(*args, **kwargs):
            await asyncio.Future()
        # Exercise the production timeout. A 30 ms override could cancel normal
        # SQLite I/O before reaching this deliberately stalled broadcaster.
        with patch.object(StreamHub, "put", side_effect=stalled):
            answer = await asyncio.wait_for(ledger.wrap(raw, "one", "chat", 32768).create(
                [UserMessage(content="hello", source="user")]), 10)
        self.assertEqual(answer.content, "answer")
        raw.create.assert_awaited_once()
        stats = usage_summary(await self.rows(ledger), ledger.limits)
        self.assertEqual(stats["revision"], 3)
        self.assertEqual(stats["reported_input_tokens"], 9)

    async def test_usage_revision_orders_reservations_settlement_and_restart(self):
        ledger = await self.ledger()
        revisions = [usage_summary(await self.rows(ledger), ledger.limits)["revision"]]
        first, _ = await ledger.reserve("one", "chat", input_estimate=100, output_limit=128)
        revisions.append(usage_summary(await self.rows(ledger), ledger.limits)["revision"])
        await ledger.settle(first, "complete", time.monotonic())
        revisions.append(usage_summary(await self.rows(ledger), ledger.limits)["revision"])
        await ledger.reserve("two", "chat", input_estimate=100, output_limit=128)
        revisions.append(usage_summary(await self.rows(ledger), ledger.limits)["revision"])
        async with self.factory() as db:
            await recover_interrupted_runs(db)
        await self.engine.dispose()
        revisions.append(usage_summary(await self.rows(ledger), ledger.limits)["revision"])
        self.assertEqual(revisions, [0, 2, 3, 5, 6])

    async def test_auxiliary_title_cannot_bypass_a_one_call_chat_budget(self):
        async with self.factory() as db:
            db.add(BudgetSettings(id="default", max_model_calls=1))
            await db.commit()
        receipt, tasks = await self.start()
        title = SimpleNamespace(create=AsyncMock(), close=AsyncMock())
        with patch("app.routers.single_chat.create_model_client", return_value=ReplayChatCompletionClient(["Answer"])), \
             patch("app.services.sessions.titles.create_model_client", return_value=title):
            await tasks()
            if SessionTitleTasks._tasks:
                await asyncio.gather(*list(SessionTitleTasks._tasks.values()))
        title.create.assert_not_awaited()
        async with self.factory() as db:
            run = await db.get(ResearchRun, receipt["run_id"])
            snapshot = await session_research(db, "session")
        self.assertEqual(run.status, "done")
        self.assertEqual(snapshot["runs"][0]["stats"]["usage"]["model_calls"], 1)

    async def test_budget_snapshot_is_immutable_and_insufficient_starts_do_not_save_messages(self):
        async with self.factory() as db:
            db.add(BudgetSettings(id="default", max_model_calls=1))
            await db.commit()
        with self.assertRaises(HTTPException) as caught:
            await self.start(mode="discussion")
        self.assertEqual(caught.exception.status_code, 400)
        async with self.factory() as db:
            self.assertEqual(list((await db.scalars(select(SessionMessage))).all()), [])
            (await db.get(BudgetSettings, "default")).max_model_calls = 40
            await db.commit()
        receipt, tasks = await self.start(mode="discussion")
        async with self.factory() as db:
            (await db.get(BudgetSettings, "default")).max_model_calls = 1
            await db.commit()
        with patch("app.services.discussion.debate_service.create_model_client",
                   side_effect=lambda _: ReplayChatCompletionClient(["proposal", "review", "answer"])):
            await tasks()
        async with self.factory() as db:
            run = await db.get(ResearchRun, receipt["run_id"])
        self.assertEqual(run.status, "done")
        self.assertEqual(run.options["budget"]["max_model_calls"], 40)


if __name__ == "__main__":
    unittest.main()
