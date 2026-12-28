"""Reserve before dispatch; failed/unknown calls keep their conservative reservation."""
import asyncio
import json
import logging
import math
import time
from datetime import datetime
from weakref import WeakValueDictionary

from autogen_core.models import ChatCompletionClient, CreateResult
from fastapi import HTTPException
from sqlalchemy import select

from app.models.research import ResearchRun
from app.models.run_budget import BudgetLimits, RunUsage
from app.repositories.budgets import get_limits
from app.services.discussion.context import count_tokens
from app.services.discussion.input_context import ContextLimitError, output_budget
from app.services.discussion.model_response import INCOMPLETE_REASONS, IncompleteStream, require_complete
from app.services.discussion.errors import describe_error

logger = logging.getLogger(__name__)
AUXILIARY = {"response", "session_title", "memory_extract", "file_reading"}
USAGE_UPDATE_TIMEOUT = 2.0


class BudgetExceeded(ValueError):
    error_code = "budget_exceeded"


STAGES = ("search_plan", "proposal", "review", "response", "aggregation", "maintenance")


def stage_plan(limits, model_count, web_search, response_limit):
    # No additional spending: partition the configured total, then release unused
    # earlier allocations when every participant has settled. Protect each peer.
    weights = [14, 28, 32, 6, 18, 2] if web_search else [0, 35, 39, 6, 18, 2]
    reviewers = model_count if model_count > 1 else 0
    if not reviewers:
        weights[4] += weights[2]
        weights[2] = 0
    if not response_limit or not reviewers:
        weights[4] += weights[3]
        weights[3] = 0
    counts = [model_count if web_search else 0, model_count, reviewers, min(response_limit, reviewers), 1, 2]
    return {name: {"tokens": limits.max_total_tokens * weight // 100, "calls": count}
            for name, weight, count in zip(STAGES, weights, counts)}


async def capture_budget(db, model_count, mode, web_search, response_limit=None):
    limits = await get_limits(db)
    reviewers = model_count if model_count > 1 else 0
    core_calls = (model_count + reviewers + 1 if mode == "discussion" else 1) + (model_count if web_search else 0)
    if limits.enforce_limits and limits.max_model_calls < core_calls:
        raise HTTPException(400, f"本轮至少需要 {core_calls} 次模型调用，请提高设置中的整轮调用上限或减少参与模型")
    if limits.enforce_limits and web_search and limits.max_search_calls < model_count:
        raise HTTPException(400, "搜索预算不足以让每个模型独立搜索，请提高整轮搜索上限或减少参与模型")
    if response_limit is not None and response_limit > limits.max_response_models:
        raise HTTPException(400, "回应模型数超过设置中的整轮上限")
    responses = limits.max_response_models if response_limit is None else response_limit
    return {**limits.model_dump(), "core_model_calls": core_calls,
            "response_limit": limits.max_response_models if response_limit is None else response_limit,
            "aggregation_reserve_tokens": 0,
            "allocation_version": 2,
            "stages": stage_plan(limits, model_count, web_search, responses) if mode == "discussion" and limits.enforce_limits else {}}


def token_charge(row):
    if row.kind != "model" or row.status == "blocked":
        return 0
    if row.input_tokens is not None and row.output_tokens is not None:
        return row.input_tokens + row.output_tokens
    return row.estimated_input_tokens + row.output_limit


def usage_summary(rows, limits):
    models = [row for row in rows if row.kind == "model" and row.status != "blocked"]
    searches = [row for row in rows if row.kind == "search" and row.status != "blocked"]
    reported = [row for row in models if row.input_tokens is not None and row.output_tokens is not None]
    charged = sum(token_charge(row) for row in models)
    return {
        # Rows are append-only and settle once. This survives restarts and lets
        # clients reject older snapshots delivered after a newer event.
        "revision": 2 * len(rows) + sum(row.status != "running" for row in rows),
        "limits": limits, "model_calls": len(models), "search_calls": len(searches),
        "reported_input_tokens": sum(row.input_tokens for row in reported),
        "reported_output_tokens": sum(row.output_tokens for row in reported),
        "unreported_model_calls": len(models) - len(reported),
        "accounted_tokens": charged, "running_calls": sum(row.status == "running" for row in rows),
        "blocked_calls": sum(row.status == "blocked" for row in rows),
        "overrun_tokens": max(0, charged - limits.get("max_total_tokens", charged)) if limits.get("enforce_limits", True) else 0,
        "calls": [{"id": row.id, "model_id": row.model_id, "kind": row.kind, "phase": row.phase,
                   "status": row.status, "input_tokens": row.input_tokens, "output_tokens": row.output_tokens,
                   "reserved_tokens": token_charge(row) if row.input_tokens is None else 0,
                   "elapsed_ms": row.elapsed_ms, "reason": row.reason} for row in rows],
    }


class RunBudget:
    # Production also takes a database row lock. The local lock serializes SQLite
    # and independent wrappers sharing a run; weak references do not leak old runs.
    _locks = WeakValueDictionary()

    def __init__(self, db_factory, run_id, options, mode="discussion"):
        self.factory, self.run_id = db_factory, run_id
        self._session_id = None
        self.limits = options.get("budget") or {
            **BudgetLimits().model_dump(), "core_model_calls": 0,
            "aggregation_reserve_tokens": 0,
        }
        self.model_ids = options.get("model_ids", [])
        self.lock = self._locks.setdefault(run_id, asyncio.Lock())
        self.closed_stages = set()
        self._response_count = None

    def query_limit(self, model_id, per_model):
        if not self.limits.get("enforce_limits", True):
            return per_model
        # Allocate before parallel research. One participant cannot consume
        # another's independent-search allowance.
        count = max(1, len(self.model_ids))
        quotient, remainder = divmod(self.limits["max_search_calls"], count)
        index = self.model_ids.index(model_id) if model_id in self.model_ids else count
        return min(per_model, quotient + (index < remainder))

    def wrap(self, client, model_id, phase, context_window, image_token_cost=4096):
        return MeteredClient(client, self, model_id, phase, context_window, image_token_cost)

    def _remaining_core(self, participants):
        remaining = self.limits.get("core_model_calls", 0) - len(participants)
        # Once the phase barrier has closed, skipped seats cannot be dispatched.
        # Never withhold extra slots on their behalf at the expense of a real objection.
        stages = self.limits.get("stages") or {}
        for stage in self.closed_stages.intersection({"search_plan", "proposal", "review"}):
            expected = stages.get(stage, {}).get("calls", 0)
            remaining -= max(0, expected - sum(phase == stage for _, phase in participants))
        return max(0, remaining)

    async def plan_responses(self, requested: int) -> int:
        """Avoid doomed optional calls. The reservation lock still enforces the final limit."""
        if requested and self.limits.get("enforce_limits", True):
            async with self.factory() as db:
                calls = (await db.execute(select(RunUsage.model_id, RunUsage.phase).where(
                    RunUsage.run_id == self.run_id, RunUsage.kind == "model", RunUsage.status != "blocked"))).all()
            participants = {(row.model_id, row.phase) for row in calls if row.phase not in AUXILIARY}
            available = self.limits["max_model_calls"] - len(calls) - self._remaining_core(participants)
            requested = min(requested, max(0, available))
        self._response_count = requested
        return requested

    def _allowance(self, rows, model_id, phase):
        if not self.limits.get("enforce_limits", True):
            return None
        calls = [row for row in rows if row.kind == "model" and row.status != "blocked"]
        remaining = self.limits["max_total_tokens"] - sum(token_charge(row) for row in calls)
        stages = self.limits.get("stages")
        if not stages:
            held = self.limits.get("aggregation_reserve_tokens", 0)
            return max(0, remaining - (0 if phase == "aggregation" else held))
        stage = phase if phase in stages else "maintenance"
        index = STAGES.index(stage)
        held = 0
        for name, plan in stages.items():
            if name == stage:
                continue
            used = [row for row in calls if (row.phase if row.phase in stages else "maintenance") == name]
            participants = {(row.model_id, row.phase) for row in used}
            complete = name in self.closed_stages or (len(participants) >= plan["calls"] and all(row.status != "running" for row in used))
            if STAGES.index(name) > index or not complete:
                held += max(0, plan["tokens"] - sum(token_charge(row) for row in used))
        current = [row for row in calls if (row.phase if row.phase in stages else "maintenance") == stage]
        peers = {(row.model_id, row.phase) for row in current if (row.model_id, row.phase) != (model_id, phase)}
        planned = stages[stage]["calls"]
        if stage == "response" and self._response_count is not None:
            planned = min(planned, self._response_count)
        slots = max(1, planned - len(peers))
        return max(0, (remaining - held) // slots)

    async def allowance(self, model_id, phase):
        if not self.limits.get("enforce_limits", True):
            return None
        async with self.factory() as db:
            rows = list((await db.scalars(select(RunUsage).where(RunUsage.run_id == self.run_id))).all())
        return self._allowance(rows, model_id, phase)

    async def record_input_block(self, model_id, phase, reason):
        # Input fitting can reject a call before a streaming message/reservation
        # exists. Keep that zero-spend decision visible in the same ledger.
        async with self.lock, self.factory() as db:
            db.add(RunUsage(run_id=self.run_id, model_id=model_id, kind="model", phase=phase,
                            status="blocked", reason=reason, estimated_input_tokens=0, output_limit=0))
            await db.commit()
        await self.publish()

    def output_limit(self, context_window, phase, allowance=None):
        desired = output_budget(context_window, self.limits["max_output_tokens"])
        if phase == "search_plan":
            desired = min(desired, 4096)
        if allowance is not None and self.limits.get("stages"):
            desired = min(desired, max(128, int(allowance * (0.85 if phase == "search_plan" else 0.45))))
        return desired

    async def reserve(self, model_id, phase, *, kind="model", input_estimate=0, output_limit=0):
        reason = None
        async with self.lock, self.factory() as db:
            run = (await db.execute(select(ResearchRun.status, ResearchRun.session_id)
                                    .where(ResearchRun.id == self.run_id).with_for_update())).one_or_none()
            if run is None or run.status in ("cancelling", "cancelled", "interrupted"):
                raise asyncio.CancelledError()
            if run.status in ("done", "partial", "failed") and phase != "session_title":
                raise BudgetExceeded("本轮已经结束，不再发起新调用")
            self._session_id = run.session_id
            limited = self.limits.get("enforce_limits", True)
            if limited:
                rows = list((await db.scalars(select(RunUsage).where(RunUsage.run_id == self.run_id))).all())
                calls = [row for row in rows if row.kind == kind and row.status != "blocked"]
            if limited and kind == "search":
                if len(calls) >= self.limits["max_search_calls"]:
                    reason = "已达到本轮搜索次数上限"
            elif limited:
                core_participants = {(row.model_id, row.phase) for row in calls if row.phase not in AUXILIARY}
                core_remaining = self._remaining_core(core_participants)
                slots = self.limits["max_model_calls"] - len(calls)
                extra_call = phase in AUXILIARY or (model_id, phase) in core_participants
                if slots <= (core_remaining if extra_call else 0):
                    reason = "模型调用预算不足，已为独立分析、审阅和汇总保留次数"
                remaining = self._allowance(rows, model_id, phase)
                if not self.limits.get("stages") and phase in AUXILIARY and not any(row.phase == "aggregation" for row in calls):
                    auxiliary_remaining = self.limits["max_total_tokens"] // 4 - sum(
                        token_charge(row) for row in calls if row.phase in AUXILIARY)
                    remaining = min(remaining, auxiliary_remaining)
                output_limit = min(output_limit, max(0, remaining - input_estimate))
                if output_limit < 128:
                    reason = (f"本阶段可用预算约 {max(0, remaining):,} Token，输入预计需要 {input_estimate:,} Token；"
                              "已为其他参与模型和汇总保留额度，本次未调用。可提高预算或切换为不限整轮预算。")
            row = RunUsage(run_id=self.run_id, model_id=model_id, kind=kind, phase=phase,
                           status="blocked" if reason else "running", reason=reason,
                           estimated_input_tokens=0 if reason else input_estimate,
                           output_limit=0 if reason else output_limit)
            db.add(row)
            await db.commit()
        if reason:
            await self.publish()
            raise BudgetExceeded(reason)
        await self.publish()
        return row.id, row.output_limit

    async def publish(self):
        try:
            await asyncio.wait_for(self._publish(), USAGE_UPDATE_TIMEOUT)
        except Exception as error:
            logger.warning("Usage update unavailable: %s", type(error).__name__)

    async def _publish(self):
        from app.services.discussion.stream_hub import StreamHub
        async with self.factory() as db:
            # Ownership and cancellation are checked again under the row lock
            # for every reservation. Only the immutable notification address is cached.
            session_id = self._session_id or await db.scalar(
                select(ResearchRun.session_id).where(ResearchRun.id == self.run_id))
            if session_id is None:
                return
            rows = list((await db.scalars(select(RunUsage).where(RunUsage.run_id == self.run_id)
                                         .order_by(RunUsage.created_at, RunUsage.id))).all())
            payload = usage_summary(rows, self.limits)
        await StreamHub.put(session_id, {"type": "usage", "usage": payload}, run_id=self.run_id)

    async def settle(self, call_id, status, started, result=None, error=None):
        usage = getattr(result, "usage", None)
        incoming, outgoing = getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None)
        valid = all(type(value) is int and value >= 0 for value in (incoming, outgoing)) and incoming + outgoing > 0
        async with self.lock, self.factory() as db:
            row = await db.get(RunUsage, call_id)
            if row and row.status == "running":
                row.status, row.finished_at = status, datetime.now()
                row.elapsed_ms = round((time.monotonic() - started) * 1000)
                if valid:
                    row.input_tokens, row.output_tokens = incoming, outgoing
                if status == "failed":
                    row.reason = (describe_error(error).message if error else
                                  INCOMPLETE_REASONS.get(getattr(result, "finish_reason", None), row.reason))
                await db.commit()

    async def settle_safely(self, *args):
        for attempt in range(3):
            try:
                await asyncio.wait_for(self.settle(*args), 1)
                await self.publish()
                return
            except Exception as error:
                # Retry persistence only; never retry the model for telemetry.
                logger.warning("Usage settlement pending: %s", type(error).__name__)
                if attempt < 2:
                    await asyncio.sleep(.05)


class MeteredClient(ChatCompletionClient):
    def __init__(self, client, budget, model_id, phase, context_window, image_token_cost=4096):
        self.client, self.budget, self.model_id, self.phase = client, budget, model_id, phase
        self.image_token_cost = image_token_cost
        self.context_window = context_window
        self.output_limit = budget.output_limit(context_window, phase)
        self._active_stream = None

    @staticmethod
    def _check_cancelled(kwargs):
        token = kwargs.get("cancellation_token")
        if token and token.is_cancelled():
            raise asyncio.CancelledError()

    def check_window(self, messages, requested_output: int) -> tuple[int, int]:
        """Pure local check shared by synthesis selection and the final SDK guard."""
        # Estimate text/roles with a margin; never persist prompts or credentials.
        text = json.dumps([{"role": type(item).__name__, "content": getattr(item, "content", "")}
                           for item in messages], ensure_ascii=False, default=str)
        from autogen_core import Image
        image_count = sum(isinstance(part, Image) for message in messages
                          if isinstance(message.content, list) for part in message.content)
        estimate = math.ceil(count_tokens(text) * 1.15) + 64 + image_count * self.image_token_cost
        room = self.context_window - estimate
        if room < min(128, requested_output):
            raise ContextLimitError(f"这个模型一次最多处理 {self.context_window:,} 个 Token。"
                                    "本次输入过长，请减少附件或换用支持更长对话的模型。")
        return estimate, min(requested_output, room)

    async def _reserve(self, messages, kwargs):
        self._check_cancelled(kwargs)
        args = dict(kwargs.get("extra_create_args") or {})
        limit = min(self.output_limit, int(args.get("max_tokens", self.output_limit)))
        allowance = await self.budget.allowance(self.model_id, self.phase)
        limit = min(limit, self.budget.output_limit(self.context_window, self.phase, allowance))
        # The SDK may add system and agent messages after fitting the transcript.
        # Enforce the deployment limit even for auxiliary calls and unlimited runs.
        try:
            estimate, limit = self.check_window(messages, limit)
        except ContextLimitError as error:
            await self.budget.record_input_block(self.model_id, self.phase, str(error))
            raise
        if hasattr(self.client, "request_options"):
            args = {**self.client.request_options(self.phase, limit), **args}
        call_id, limit = await self.budget.reserve(self.model_id, self.phase, input_estimate=estimate, output_limit=limit)
        args["max_tokens"] = limit
        return call_id, {**kwargs, "extra_create_args": args}

    async def create(self, messages, **kwargs):
        call_id, kwargs = await self._reserve(messages, kwargs)
        started, result, status, error = time.monotonic(), None, "failed", None
        try:
            self._check_cancelled(kwargs)
            from app.services.discussion.timeouts import call_timeout
            async with asyncio.timeout(call_timeout(self.phase)):
                result = await self.client.create(messages, **kwargs)
            self._check_cancelled(kwargs)
            require_complete(result)
            status = "complete"
            return result
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except Exception as exc:
            status = "failed"
            error = exc
            raise
        finally:
            await self.budget.settle_safely(call_id, status, started, result, error)

    def create_stream(self, messages, **kwargs):
        # One wrapper belongs to one agent call. Keep a reference because
        # AutoGen nests async generators and does not close the inner iterator
        # if the consumer exits between SDK packets (e.g. a failed SSE write).
        self._active_stream = self._stream(messages, **kwargs)
        return self._active_stream

    async def close_stream(self):
        stream, self._active_stream = self._active_stream, None
        if stream is not None:
            await stream.aclose()

    async def _stream(self, messages, **kwargs):
        call_id, kwargs = await self._reserve(messages, kwargs)
        started, result, status, error = time.monotonic(), None, "failed", None
        try:
            self._check_cancelled(kwargs)
            from app.services.discussion.timeouts import call_timeout, MODEL_IDLE_TIMEOUT
            stream = self.client.create_stream(messages, **kwargs)
            try:
                async with asyncio.timeout(call_timeout(self.phase)):
                    while True:
                        try:
                            item = await asyncio.wait_for(anext(stream), MODEL_IDLE_TIMEOUT)
                        except StopAsyncIteration:
                            break
                        if isinstance(item, CreateResult):
                            result = item
                            self._check_cancelled(kwargs)
                            require_complete(result)
                            status = "complete"
                        self._check_cancelled(kwargs)
                        yield item
            finally:
                if hasattr(stream, 'aclose'):
                    try:
                        async with asyncio.timeout(2):
                            await stream.aclose()
                    except Exception:
                        logger.warning('Model stream cleanup did not finish')
            if result is None:
                raise IncompleteStream()
        except GeneratorExit:
            token = kwargs.get("cancellation_token")
            if token and token.is_cancelled():
                status = "cancelled"
            raise
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except Exception as exc:
            status = "failed"
            error = exc
            raise
        finally:
            await self.budget.settle_safely(call_id, status, started, result, error)

    async def close(self):
        await self.client.close()

    def actual_usage(self):
        return self.client.actual_usage()

    def total_usage(self):
        return self.client.total_usage()

    def count_tokens(self, messages, *, tools=()):
        return self.client.count_tokens(messages, tools=tools)

    def remaining_tokens(self, messages, *, tools=()):
        return self.client.remaining_tokens(messages, tools=tools)

    @property
    def capabilities(self):
        return self.client.capabilities

    @property
    def model_info(self):
        return self.client.model_info
