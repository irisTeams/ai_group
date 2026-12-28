"""Independent proposals, peer review, bounded responses and one synthesis."""
import asyncio
import json
import logging
from typing import Optional

from autogen_agentchat.agents import AssistantAgent
from autogen_core import CancellationToken
from autogen_core.models import SystemMessage

from app.models.orm import ModelConfig
from app.models.research import ResearchRun
from app.repositories.sessions import (
    get_session, create_message, count_messages,
    next_round_number,
)
from app.repositories.models import get_model_config
from app.services.discussion.model_client import create_model_client
from app.services.discussion.runtime_config import RuntimeConfig
from app.services.discussion.finalization import close_resource
from app.services.discussion.stream_hub import StreamHub
from app.services.projects.context import context_prompt, shared_context_sources
from app.services.discussion.task_intent import task_instructions
from app.services.discussion.input_context import ContextLimitError, fit_input, attachment_capacity, generation_capacity
from app.services.attachments.reading import AttachmentReader
from app.services.attachments.policy import MIN_DOCUMENT_TOKENS
from app.services.discussion.claims import DISCUSSION_PROTOCOL_VERSION, discussion_metadata, peer_text, render_discussion_content
from app.services.discussion.review_material import response_sections, review_sections, synthesis_sections
from app.services.discussion.review_plan import evidence_groups, plan_responses, plan_reviews
from app.services.discussion.budget import RunBudget, BudgetExceeded
from app.services.discussion.errors import describe_error
from app.services.discussion.answer_stream import AnswerStream
from app.services.discussion.model_response import EmptyModelResponse, IncompleteModelResponse
from app.repositories.research import get_search_settings
from app.services.web_search.research import IndependentResearch, ResearchContext, evidence_context, resolve_citations
from app.services.discussion.prompts import (
    get_proposal_system_prompt,
    get_debate_system_prompt,
    AGGREGATION_SYSTEM_PROMPT,
    DEBATE_ASSIGNMENT,
    AGGREGATION_ASSIGNMENT,
    RESPONSE_SYSTEM_PROMPT,
)
from app.services.discussion.context import get_context_window
from app.services.discussion.history import SessionHistory, load_history, model_history_context, select_history

from app.repositories.attachments import resolve as resolve_attachments
from app.services.attachments.parser import model_message
from app.services.models.input_policy import image_token_reserve

logger = logging.getLogger(__name__)

# Stop reusing a known unavailable connection in later stages. A refusal or
# truncated answer is not an availability error and must never be retried here.
UNAVAILABLE = {"authentication", "permission", "quota", "rate_limit", "model_not_found",
               "connection", "timeout", "upstream"}


class ParticipantUnavailable(ValueError):
    error_code = "configuration"


class DiscussionService:

    _cancelled_sessions: set[tuple[str, str | None]] = set()
    _tokens_by_session: dict[tuple[str, str | None], list[CancellationToken]] = {}

    def __init__(self, db_session, run_id: str | None = None, web_search: bool = False,
                 runtime: RuntimeConfig | None = None, budget: RunBudget | None = None):
        self.db = db_session
        self.run_id = run_id
        self.web_search = web_search
        self.runtime = runtime
        self._clients = {}
        self._current_round = 1
        self._research: dict[str, ResearchContext] = {}
        self._search_config = None
        self._failed_models: set[str] = set()
        self._unavailable: dict[str, str] = {}
        self._aggregation_fallback: dict | None = None
        self._history_by_model: dict[str, list[dict]] = {}
        self._model_map: dict[str, ModelConfig] = {}
        self._history = SessionHistory()
        self._attachments = []
        self._attachment_reader = None
        self._attachment_question = ''
        self._context_snapshot = {}
        self._task_intent = None
        self._run_date = None
        self._shared_sources = []
        self._partial_messages: dict[str, str] = {}
        self._claim_prefixes: dict[str, str] = {}
        self._response_limit = 3
        self._deliberation = {}
        self.budget = budget

    def _client(self, model_id, phase):
        client = self._clients[model_id]
        return self.budget.wrap(client, model_id, phase, self._model_map[model_id].context_window,
                                image_token_reserve(self._model_map[model_id])) if self.budget else client

    async def close(self):
        clients = {id(value): value for value in self._clients.values()}.values()
        await asyncio.gather(*(close_resource(client) for client in clients))

    def _sources(self, model_id: str, phase: str) -> list[dict]:
        if phase == "proposal":
            return self._shared_sources + self._research.get(model_id, ResearchContext()).sources
        return self._combined_sources()

    def _combined_sources(self) -> list[dict]:
        return self._shared_sources + [source for mid in self._model_map if mid in self._research
                                       for source in self._research[mid].sources]

    def _research_warning(self, model_id: str, phase: str) -> str:
        """Share coverage gaps along with evidence, never raw errors or queries."""
        if not self.web_search:
            return ""
        gaps = {}
        for mid, prefix in self._claim_prefixes.items():
            if phase == "proposal" and mid != model_id:
                continue
            context = self._research.get(mid)
            if context and not context.warning:
                continue
            if context and context.sources:
                reason = "部分搜索未完成"
            elif context and any(trace.get("provider") not in (None, "none") for trace in context.searches):
                reason = "未取得可用网页证据"
            else:
                reason = "未执行联网搜索"
            gaps.setdefault(reason, []).append(prefix)
        if not gaps:
            return ""
        summary = "。".join("、".join(prefixes) + reason for reason, prefixes in gaps.items())
        return summary + "。请明确说明相关信息缺口，不得把未核实的内容描述为已获独立验证。"

    @classmethod
    def cancel_session(cls, session_id: str, run_id: str | None = None):
        cls._cancelled_sessions.add((session_id, run_id))
        for token in list(cls._tokens_by_session.get((session_id, run_id), [])):
            try:
                token.cancel()
            except Exception:
                pass

    @classmethod
    def clear_cancelled(cls, session_id: str, run_id: str | None = None):
        cls._cancelled_sessions.discard((session_id, run_id))

    @classmethod
    def _register_token(cls, session_id: str, token: CancellationToken, run_id: str | None = None):
        tokens = cls._tokens_by_session.setdefault((session_id, run_id), [])
        if token not in tokens:
            tokens.append(token)
        if (session_id, run_id) in cls._cancelled_sessions:
            token.cancel()

    @classmethod
    def _unregister_token(cls, session_id: str, token: CancellationToken, run_id: str | None = None):
        tokens = cls._tokens_by_session.get((session_id, run_id))
        if not tokens:
            return
        if token in tokens:
            tokens.remove(token)
        if not tokens:
            cls._tokens_by_session.pop((session_id, run_id), None)

    def _is_cancelled(self, session_id: str) -> bool:
        return (session_id, self.run_id) in self._cancelled_sessions

    async def run_discussion(self, session_id: str, user_question: str,
                             current_round: Optional[int] = None):
        if self.run_id and self.runtime is None:
            raise ValueError("本轮缺少启动配置快照，请重新发起讨论")
        if self._is_cancelled(session_id):
            logger.info(f"讨论已被取消: {session_id}")
            return

        session = await get_session(self.db, session_id)
        if not session:
            raise ValueError(f"会话不存在: {session_id}")

        model_ids = session.model_ids
        if self.run_id:
            run = await self.db.get(ResearchRun, self.run_id)
            if self.budget is None:
                from app.core.database import AsyncSessionLocal
                self.budget = RunBudget(AsyncSessionLocal, self.run_id, run.options)
            model_ids = run.options.get("model_ids", model_ids)
            self._context_snapshot = run.context_snapshot or {}
            self._task_intent = run.options.get("task_intent")
            self._run_date = run.created_at.date()
            self._attachments = await resolve_attachments(self.db, run.options.get("attachment_ids", []))
            self._response_limit = max(0, min(6, int(run.options.get("max_response_models", 3))))
            self._shared_sources = await shared_context_sources(self.db, self.run_id)
            if self._shared_sources:
                await StreamHub.put(session_id, {"type": "sources", "sources": self._shared_sources}, run_id=self.run_id)
        if isinstance(model_ids, str):
            model_ids = json.loads(model_ids)
        if not model_ids:
            raise ValueError("会话未配置参与模型")

        self._current_round = current_round or await next_round_number(self.db, session_id)
        self._session_chief_id = run.options.get("chief_judge_id") if self.run_id else session.chief_judge_id
        if self.web_search:
            self._search_config = self.runtime.search if self.runtime else await get_search_settings(self.db)
            if self._search_config is None:
                raise ValueError("本轮缺少联网搜索配置")
        logger.info(f"当前讨论轮次: {self._current_round}")

        self._attachment_question = user_question
        self._history = await load_history(
            self.db, session_id, self._current_round, self._context_snapshot, question=user_question,
            current=self._attachments)
        await self._load_models(model_ids)

        if self._is_cancelled(session_id):
            return
        await self._update_session_phase(session_id, "proposal")
        proposal_results = await self._run_proposal_phase(session_id, user_question)
        if self.budget:
            self.budget.closed_stages.update(("search_plan", "proposal"))
        if not proposal_results and not self._is_cancelled(session_id):
            raise RuntimeError("所有参与模型均未完成独立分析，本轮没有可汇总的方案")
        logger.info(f"提案层完成，{len(proposal_results)} 个模型输出方案")

        if self._is_cancelled(session_id):
            return
        await self._update_session_phase(session_id, "debate")
        debate_results = await self._run_debate_phase(session_id, user_question, proposal_results)
        logger.info(f"辩论层完成，{len(debate_results)} 条辩论消息")

        if self._is_cancelled(session_id):
            return
        await self._update_session_phase(session_id, "aggregation")
        aggregation_result = await self._run_aggregation_phase(
            session_id, user_question, proposal_results, debate_results
        )
        logger.info(f"聚合层完成")
        if self._is_cancelled(session_id):
            return "cancelled"
        if not aggregation_result or aggregation_result.get("status") != "complete":
            raise RuntimeError("主模型汇总失败，已保存其他模型的分析")
        degraded = (bool(self._failed_models) or len(proposal_results) < len(self._model_map)
                    or any(context.warning for context in self._research.values()))
        status = "partial" if degraded else "done"
        await self._update_session_phase(session_id, status, preview=aggregation_result["content"][:100])
        logger.info(f"讨论完成: {session_id}")
        return status

    async def _load_models(self, model_ids: list[str]):
        for mid in model_ids:
            model = self.runtime.model(mid) if self.runtime else await get_model_config(self.db, mid)
            if not model or not model.enabled:
                self._failed_models.add(mid)
                continue
            self._model_map[mid] = model
            self._history_by_model[mid] = select_history(
                self._history.messages, mid, model.context_window or get_context_window(model.model_name),
                model=model, current=self._attachments)
            try:
                self._clients[mid] = create_model_client(model)
            except Exception as error:
                # Keep a bad local connection from taking down other providers.
                # Do not expose constructor exceptions that may contain secrets.
                self._unavailable[mid] = "模型连接初始化失败，请检查模型类型、接口地址和密钥。"
                logger.warning("模型连接初始化失败: %s", type(error).__name__)

        if not self._model_map:
            raise ValueError("没有可用的模型")
        self._claim_prefixes = {mid: f"P{index}" for index, mid in enumerate(self._model_map, 1)}
        chief_id = self._session_chief_id
        if chief_id not in self._model_map:
            chief_id = next((mid for mid, model in self._model_map.items() if model.is_chief_judge),
                            next(iter(self._model_map)))
        self._chief_judge_id = chief_id

    async def _run_proposal_phase(
        self, session_id: str, user_question: str
    ) -> list[dict]:
        tasks = []
        for mid, model in self._model_map.items():
            task = self._propose_with_research(
                model_id=mid,
                model_name=model.name,
                session_id=session_id,
                phase="proposal",
                user_message=user_question,
                system_prompt=get_proposal_system_prompt(self._claim_prefixes[mid], has_peers=len(self._model_map) > 1),
                discussion_context={"kind": "proposal", "prefix": self._claim_prefixes[mid]},
            )
            tasks.append(task)

        results = await asyncio.gather(*tasks, return_exceptions=True)

        proposal_results = []
        for mid, r in zip(self._model_map, results):
            if isinstance(r, BaseException):
                if isinstance(r, asyncio.CancelledError) and self._is_cancelled(session_id):
                    continue
                self._failed_models.add(mid)
                logger.error("提案调用失败: %s", type(r).__name__)
            elif r.get("status") == "complete":
                proposal_results.append(r)

        return proposal_results

    async def _propose_with_research(self, **kwargs):
        session_id, model_id = kwargs["session_id"], kwargs["model_id"]
        if self.web_search and self.run_id and model_id not in self._unavailable:
            from app.core.database import AsyncSessionLocal
            token = CancellationToken()
            self._register_token(session_id, token, self.run_id)
            try:
                self._research[model_id] = await IndependentResearch(AsyncSessionLocal).collect(
                    run_id=self.run_id, session_id=session_id, model_id=model_id,
                    model_name=kwargs["model_name"], client=self._clients[model_id],
                    question=kwargs["user_message"], config=self._search_config, token=token,
                    budget=self.budget, context_window=self._model_map[model_id].context_window, run_date=self._run_date,
                )
            finally:
                self._unregister_token(session_id, token, self.run_id)
        return await self._call_agent(**kwargs)

    async def _run_debate_phase(
        self, session_id: str, user_question: str,
        proposal_results: list[dict],
    ) -> list[dict]:
        claims = [{**claim, "model_id": result["model_id"], "model_name": result["model_name"],
                   "message_id": result["msg_id"]}
                  for result in proposal_results for claim in result.get("discussion", {}).get("claims", [])]

        reviewers = [mid for mid in self._model_map if mid not in self._unavailable]
        prefixes = self._claim_prefixes
        groups = evidence_groups(self._combined_sources())
        plan = plan_reviews(reviewers, proposal_results, groups, round_number=self._current_round)
        proposals = {result["model_id"]: result for result in proposal_results}
        slots = asyncio.Semaphore(3)

        async def review(assignment):
            async with slots:
                if self._is_cancelled(session_id):
                    return None
                mid, target_id = assignment.reviewer_id, assignment.target_id
                target_prefix = prefixes[target_id]
                sections, references = review_sections(proposal_results, prefixes, mid, target_id)
                return await self._call_agent(
                    model_id=mid, model_name=self._model_map[mid].name, session_id=session_id, phase="debate",
                    user_message=f"## 原始问题与约束\n{user_question}\n\n" + DEBATE_ASSIGNMENT.format(target=target_prefix),
                    reply_to=proposals[target_id]["msg_id"],
                    system_prompt=get_debate_system_prompt(prefixes[mid], target_prefix, assignment.focus),
                    discussion_context={"kind": "review", "references": references,
                                        "targets": [claim for claim in claims if claim["model_id"] != mid],
                                        "review_target_model_id": target_id, "review_focus": assignment.focus},
                    discussion_sections=sections,
                )

        outcomes = await asyncio.gather(*(review(item) for item in plan), return_exceptions=True)
        for assignment, outcome in zip(plan, outcomes):
            if isinstance(outcome, BaseException):
                if isinstance(outcome, asyncio.CancelledError) and self._is_cancelled(session_id):
                    continue
                self._failed_models.add(assignment.reviewer_id)
                logger.error("审阅调用失败: %s", type(outcome).__name__)
        results = [item for item in outcomes if isinstance(item, dict) and item.get("status") == "complete"]
        if self.budget:
            self.budget.closed_stages.add("review")
        completed = {item["model_id"] for item in results}
        covered = {item.target_id for item in plan if item.reviewer_id in completed}
        self._deliberation = {
            "review_assignments": [{"reviewer_id": item.reviewer_id, "target_id": item.target_id,
                                    "focus": item.focus, "completed": item.reviewer_id in completed} for item in plan],
            "unreviewed_model_ids": [mid for mid in proposals if mid not in covered],
        }
        responses = await self._respond_to_challenges(session_id, user_question, proposal_results, results, claims, groups)
        if self.budget:
            self.budget.closed_stages.add("response")
        return [*results, *responses]

    async def _respond_to_challenges(self, session_id, question, proposals, reviews, claims, groups):
        challenges = [{**item, "review_message_id": review["msg_id"], "reviewer": review["model_name"]}
                      for review in reviews for item in review.get("discussion", {}).get("challenges", [])]
        plans = [item for item in plan_responses(claims, challenges, groups, round_number=self._current_round)
                 if item.author_id not in self._unavailable]
        count = min(len(plans), self._response_limit)
        if self.budget and count:
            count = await self.budget.plan_responses(count)
        selected = plans[:count]
        skipped = [target["id"] for item in plans[count:] for target in item.targets]
        attempted = []
        slots = asyncio.Semaphore(3)

        async def respond(item):
            async with slots:
                if self._is_cancelled(session_id):
                    return None
                mid = item.author_id
                attempted.append(mid)
                sections, references = response_sections(item.targets, item.objections)
                return await self._call_agent(
                    model_id=mid, model_name=self._model_map[mid].name, session_id=session_id, phase="debate",
                    user_message=f"## 原始问题与约束\n{question}\n只回应下方质疑，以可见的依据为准。",
                    discussion_sections=sections, reply_to=item.objections[0]["review_message_id"],
                    system_prompt=RESPONSE_SYSTEM_PROMPT.format(prefix=self._claim_prefixes[mid]),
                    discussion_context={"kind": "response", "targets": item.targets, "references": references},
                )

        outcomes = await asyncio.gather(*(respond(item) for item in selected), return_exceptions=True)
        for item, outcome in zip(selected, outcomes):
            if isinstance(outcome, BaseException):
                if isinstance(outcome, asyncio.CancelledError) and self._is_cancelled(session_id):
                    continue
                self._failed_models.add(item.author_id)
                logger.error("作者回应失败: %s", type(outcome).__name__)
            elif outcome and outcome.get("error_code") == "budget_exceeded":
                skipped.extend(target["id"] for target in item.targets)
        responses = [result for result in outcomes if isinstance(result, dict) and result.get('status') == 'complete']
        dispositions = {item["claim_id"]: item["disposition"] for result in responses
                        for item in result.get("discussion", {}).get("responses", [])}
        challenged = list(dict.fromkeys(item["claim_id"] for item in challenges))
        self._deliberation = {
            **self._deliberation,
            "response_priorities": [{"author_id": item.author_id, "reason": item.priority,
                                     "claim_ids": [claim["id"] for claim in item.targets]} for item in plans],
            "protocol_version": DISCUSSION_PROTOCOL_VERSION, "claims": claims, "challenges": challenges,
            "participant_count": len(self._model_map), "proposal_count": len(proposals),
            "review_count": len(reviews), "response_count": len(responses),
            "response_model_limit": self._response_limit, "response_models_attempted": attempted,
            "unanswered_claim_ids": [claim_id for claim_id in challenged if claim_id not in dispositions],
            "pending_verification_claim_ids": [key for key, value in dispositions.items() if value == "待核实"],
            "withdrawn_claim_ids": [key for key, value in dispositions.items() if value == "撤回"],
            "revised_claim_ids": [key for key, value in dispositions.items() if value == "修订"],
            "budget_skipped_claim_ids": list(dict.fromkeys(skipped)),
            "unstructured_proposal_models": [item["model_id"] for item in proposals
                if not item.get("discussion", {}).get("claims")],
        }
        if self.run_id:
            run = await self.db.get(ResearchRun, self.run_id)
            if run:
                await self.db.refresh(run, ["stats"])
                run.stats = {**(run.stats or {}), "deliberation": self._deliberation}
                await self.db.commit()
        return responses

    async def _run_aggregation_phase(
        self, session_id: str, user_question: str,
        proposal_results: list[dict],
        debate_results: list[dict],
    ) -> Optional[dict]:
        chief_judge_id = self._chief_judge_id

        # The requested model always gets first refusal. Alternatives must
        # have submitted complete proposals in this run, in participant order.
        reason = self._unavailable.get(chief_judge_id)
        candidates = [] if reason else [chief_judge_id]
        candidates.extend(item["model_id"] for item in proposal_results
                          if item["model_id"] != chief_judge_id and item["model_id"] not in self._unavailable
                          and item.get("status") == "complete" and item["model_id"] in self._clients)
        # These caveats must survive transcript compression. Missing reviews
        # and unresolved objections are workflow facts, not votes or verdicts.
        summary = {key: self._deliberation.get(key, []) for key in (
            "unanswered_claim_ids", "pending_verification_claim_ids", "budget_skipped_claim_ids")}
        changes = {key: self._deliberation[key] for key in ("withdrawn_claim_ids", "revised_claim_ids")
                   if self._deliberation.get(key)}
        summary.update(changes)
        unresolved = set(summary["unanswered_claim_ids"]) | set(summary["pending_verification_claim_ids"])
        transcript_parts, corrections, objections = synthesis_sections(
            [*proposal_results, *debate_results], self._claim_prefixes, unresolved)
        agg_prompt = (f"## 用户问题\n{user_question}\n{AGGREGATION_ASSIGNMENT}\n"
                      f"实际收到 {len(proposal_results)} 份提案、{self._deliberation.get('review_count', 0)} 份交叉审阅。"
                      f"未回应、待核实、因预算跳过的主张编号如下。\n{json.dumps(summary, ensure_ascii=False)}")
        missing = [self._claim_prefixes[mid] for mid in self._deliberation.get("unreviewed_model_ids", [])]
        if missing:
            agg_prompt += "\n没有完成重点审阅的提案：" + "、".join(missing) + "。请直接核对依据。"
        if changes:
            agg_prompt += ("\n撤回与修订以以上已关联编号为准。不得沿用撤回或已被修订的原结论。"
                           "若修订细节未完整提供，请说明缺口。")
        if len(proposal_results) < 2 or not self._deliberation.get("review_count"):
            agg_prompt += "\n多方讨论不完整，请说明局限，不能声称已形成多模型共识。"
        if self._failed_models:
            agg_prompt += "\n以下模型有失败阶段，不得描述为全体达成共识：" + ", ".join(
                self._claim_prefixes[mid] for mid in self._model_map if mid in self._failed_models)

        for index, mid in enumerate(candidates):
            if self._is_cancelled(session_id):
                return None
            model = self._model_map[mid]
            if mid != chief_judge_id:
                self._aggregation_fallback = {"requested_model_id": chief_judge_id, "reason": reason}
                self._chief_judge_id = mid
            try:
                result = await self._call_agent(
                    model_id=mid, model_name=model.name, session_id=session_id, phase="aggregation",
                    user_message=agg_prompt, system_prompt=AGGREGATION_SYSTEM_PROMPT,
                    discussion_sections=transcript_parts, correction_sections=corrections,
                    objection_sections=objections, can_reassign=index + 1 < len(candidates),
                )
            except Exception as error:
                logger.error("聚合层调用失败: %s", type(error).__name__)
                return None
            # Only a local capacity check before creating the message can
            # request another candidate. Never retry an SDK or streaming error.
            if not result or result.get("status") != "preflight_too_large":
                return result
            self._failed_models.add(mid)
            reason = reason or "主模型的上下文窗口不足以同时容纳原问题、讨论资料和汇总回复。"
        return None

    async def _call_agent(
        self,
        model_id: str,
        model_name: str,
        session_id: str,
        phase: str,
        user_message: str,
        reply_to: Optional[str] = None,
        system_prompt: str = "",
        discussion_context: dict | None = None,
        discussion_sections: list[str] | None = None,
        correction_sections: dict[int, str] | None = None,
        objection_sections: dict[int, str] | None = None,
        can_reassign: bool = False,
    ) -> dict:
        """每个 agent 调用使用独立的数据库会话，避免并发冲突。"""
        from app.core.database import AsyncSessionLocal

        accumulated = ""
        msg_id = f"stream-{session_id}-{model_id}-{phase}-{asyncio.get_event_loop().time()}"
        db_msg = None
        answer_saved = False
        token = CancellationToken()
        message_metadata = {"aggregation_fallback": self._aggregation_fallback} if phase == "aggregation" and self._aggregation_fallback else {}
        if discussion_context:
            message_metadata["discussion"] = {key: discussion_context[key] for key in ("kind", "review_target_model_id", "review_focus")
                                      if key in discussion_context}

        async with AsyncSessionLocal() as agent_db:
            try:
                if self._is_cancelled(session_id):
                    raise asyncio.CancelledError()

                if model_id in self._unavailable:
                    raise ParticipantUnavailable(self._unavailable[model_id])
                history_context = self._history_by_model.get(model_id, [])
                sources = self._sources(model_id, phase)
                user_message += context_prompt(self._context_snapshot)
                warning = self._research_warning(model_id, phase)
                if warning:
                    user_message += "\n" + warning
                if self.web_search and not sources:
                    user_message += "\n" + evidence_context([])
                model = self._model_map[model_id]
                call_phase = (discussion_context or {}).get("kind", phase)
                system_prompt += task_instructions(self._task_intent, stage=call_phase, run_date=self._run_date)
                model_client = self._client(model_id, call_phase)
                allowance = await self.budget.allowance(model_id, call_phase) if self.budget else None
                context_window = model.context_window or get_context_window(model.model_name)
                image_tokens = image_token_reserve(model) * sum(item.kind == "image" for item in self._attachments)
                output, input_limit = None, None
                if self.budget:
                    desired = self.budget.output_limit(context_window, call_phase, allowance)
                    hint = "\n输出上限 {} Token（含思考），优先结论、必要标记与引用。"
                    output, input_limit = generation_capacity(
                        context_window=context_window, system_prompt=system_prompt, question=user_message + hint.format(desired),
                        image_tokens=image_tokens, desired_output=desired, allowance=allowance,
                        has_discussion=bool(discussion_sections), history=history_context, has_sources=bool(sources),
                        requested_prior_documents=self._history.requested_prior_documents,
                        current_documents=sum(file.kind == "document" for file in self._attachments))
                    # This wrapper belongs to one call, not the saved model.
                    model_client.output_limit = output
                    user_message += hint.format(output)
                if self._attachment_reader is None:
                    readers = [model for mid, model in self._model_map.items() if mid in self._clients]
                    self._attachment_reader = AttachmentReader(AsyncSessionLocal, readers,
                                                               clients=self._clients, run_id=self.run_id)
                capacity = attachment_capacity(
                    context_window=context_window, system_prompt=system_prompt, question=user_message,
                    output=output or 8192, image_tokens=image_tokens, max_input_tokens=input_limit,
                    has_discussion=bool(discussion_sections), has_sources=bool(sources))
                window_limit = int(context_window * .85) - (output or 8192) - 256
                if (can_reassign and (input_limit is None or input_limit >= window_limit)
                        and capacity < MIN_DOCUMENT_TOKENS * sum(file.kind == "document" for file in self._attachments)):
                    # Current uploads must be readable. Do not send a candidate
                    # for paid file traversal when its final input cannot fit.
                    return {"status": "preflight_too_large"}
                self._register_token(session_id, token, self.run_id)
                try:
                    reading, reading_stats = await self._history.prepare_files(
                        AsyncSessionLocal, self._attachment_reader, self._attachments, self._attachment_question or user_message,
                        model, self._clients[model_id],
                        self.budget, call_phase, capacity, token)
                finally:
                    self._unregister_token(session_id, token, self.run_id)
                user_message += reading
                try:
                    user_message, history_context, sources, context_stats = fit_input(
                        context_window=context_window, system_prompt=system_prompt, question=user_message,
                        history=self._history.for_readings(history_context, reading_stats), sources=sources,
                        image_tokens=image_tokens, image_token_cost=image_token_reserve(model),
                        max_input_tokens=input_limit, reserved_output_tokens=output,
                        discussion_sections=discussion_sections, correction_sections=correction_sections,
                        objection_sections=objection_sections,
                        discussion_references=(discussion_context or {}).get("references"),
                        whole_sections=call_phase == "response",
                        primary_review=call_phase == "review",
                    )
                except ContextLimitError:
                    if can_reassign:
                        return {"status": "preflight_too_large"}
                    raise
                history_context = await self._history.finalize(AsyncSessionLocal, history_context, reading_stats, context_stats)
                if discussion_context and "visible_claim_ids" in context_stats:
                    visible = set(context_stats["visible_claim_ids"])
                    discussion_context = {**discussion_context,
                                          "targets": [item for item in discussion_context["targets"] if item["id"] in visible]}
                    if call_phase == "response" and discussion_context["targets"]:
                        reply_to = discussion_context["targets"][0]["review_message_ids"][0]

                messages = [model_message(user_message, self._attachments, model=model)]
                model_context = model_history_context(history_context, model, messages, system_prompt, context_stats)
                if can_reassign and self.budget:
                    # Check the same native roles and image counts that the
                    # final guard will see, before any streaming placeholder.
                    prepared = [SystemMessage(content=system_prompt), *await model_context.get_messages(),
                                messages[0].to_model_message()]
                    try:
                        model_client.check_window(prepared, output)
                    except ContextLimitError:
                        return {"status": "preflight_too_large"}
                agent = AssistantAgent(
                    name=f"{self._claim_prefixes[model_id]}_{call_phase}",
                    model_client=model_client, system_message=system_prompt, model_client_stream=True,
                    model_context=model_context, reflect_on_tool_use=False,
                )

                msg_data = {
                    "session_id": session_id,
                    "type": "ai",
                    "model_id": model_id,
                    "content": "",
                    "phase": phase,
                    "reply_to": reply_to,
                    "round": self._current_round,
                    "metadata_": {"run_id": self.run_id, "status": "streaming",
                                  "source_ids": [source["id"] for source in sources], "context": context_stats,
                                  **message_metadata},
                }
                db_msg = await create_message(agent_db, msg_data)
                msg_id = db_msg.id
                await agent_db.commit()

                await StreamHub.put(session_id, {
                    "type": "start",
                    "phase": phase,
                    "model_id": model_id,
                    "model_name": model_name,
                    "msg_id": msg_id,
                    "reply_to": reply_to,
                    "round": self._current_round,
                    "metadata": db_msg.metadata_,
                }, run_id=self.run_id)

                self._register_token(session_id, token, self.run_id)
                answer_stream = AnswerStream()
                try:
                    await answer_stream.collect(agent, messages, token, session_id, msg_id, self.run_id)
                finally:
                    accumulated = answer_stream.content
                    self._partial_messages[msg_id] = accumulated
                    self._unregister_token(session_id, token, self.run_id)
                    if self.budget:
                        await model_client.close_stream()

                content = accumulated.strip()
                if not content:
                    raise EmptyModelResponse()

                visible_sources = {source["id"] for source in sources}
                peer_content = content
                structured = discussion_metadata(content, discussion_context, sources) if discussion_context else {}
                if structured:
                    content, peer_content = render_discussion_content(content, structured)
                    for key in ("claims", "challenges", "responses"):
                        for item in structured.get(key, []):
                            item["text"] = peer_text(item["text"], visible_sources)
                peer_content = peer_text(peer_content, visible_sources)
                content, citation_ids, unknown_ids = resolve_citations(content, sources)
                db_msg.metadata_ = {**(db_msg.metadata_ or {}), "status": "complete",
                                    "citation_ids": citation_ids, "unverified_citations": unknown_ids,
                                    **({"discussion": structured} if structured else {})}

                db_msg.content = content
                await agent_db.commit()
                answer_saved = True
                self._partial_messages.pop(msg_id, None)

                await StreamHub.publish_completion(session_id, {
                    "type": "complete",
                    "msg_id": msg_id,
                    "content": content,
                    "phase": phase,
                    "model_id": model_id,
                    "round": self._current_round,
                    "metadata": db_msg.metadata_,
                }, run_id=self.run_id)

                return {
                    "msg_id": msg_id,
                    "model_id": model_id,
                    "model_name": model_name,
                    "content": content,
                    "peer_text": peer_content,
                    "phase": phase,
                    "status": "complete",
                    "discussion": structured,
                }

            except asyncio.CancelledError:
                if db_msg is not None and not answer_saved:
                    db_msg.content = accumulated.strip()
                    db_msg.metadata_ = {**(db_msg.metadata_ or {}), "status": "cancelled"}
                    await agent_db.commit()
                    await StreamHub.put(session_id, {"type": "complete", "msg_id": msg_id,
                        "content": db_msg.content, "phase": phase, "model_id": model_id,
                        "round": self._current_round, "metadata": db_msg.metadata_}, run_id=self.run_id)
                raise
            except Exception as e:
                self._failed_models.add(model_id)
                logger.error("Agent 调用失败 (%s): %s", model_name, type(e).__name__)
                stopped = isinstance(e, IncompleteModelResponse)
                if stopped:
                    accumulated = e.content
                    self._partial_messages[msg_id] = accumulated
                failure = describe_error(e)
                error_content = failure.message
                if failure.code in UNAVAILABLE or (phase == "proposal" and failure.code == "context_limit"):
                    self._unavailable[model_id] = error_content
                visible_content = accumulated.strip() or error_content

                if db_msg is None and isinstance(e, BudgetExceeded) and self.budget:
                    await self.budget.record_input_block(model_id, (discussion_context or {}).get("kind", phase), error_content)

                error_metadata = {"run_id": self.run_id, "status": "failed", **failure.metadata(), **message_metadata}
                if stopped:
                    error_metadata["finish_reason"] = e.finish_reason
                try:
                    if db_msg is None:
                        msg_data = {
                            "session_id": session_id,
                            "type": "ai",
                            "model_id": model_id,
                            "content": visible_content,
                            "phase": phase,
                            "reply_to": reply_to,
                            "round": self._current_round,
                        }
                        db_msg = await create_message(agent_db, msg_data)
                        msg_id = db_msg.id
                    else:
                        db_msg.content = visible_content
                    db_msg.metadata_ = {**(db_msg.metadata_ or {}), **error_metadata}
                    await agent_db.commit()
                except Exception as inner_e:
                    logger.error("保存错误消息失败 (%s): %s", model_name, type(inner_e).__name__)

                await StreamHub.put(session_id, {
                    "type": "error",
                    "msg_id": msg_id,
                    "content": visible_content,
                    "error": error_content,
                    "phase": phase,
                    "model_id": model_id,
                    "round": self._current_round,
                    "metadata": error_metadata,
                }, run_id=self.run_id)

                return {
                    "msg_id": msg_id,
                    "model_id": model_id,
                    "model_name": model_name,
                    "content": error_content,
                    "error_code": failure.code,
                    "phase": phase,
                    "status": "failed",
                }

    async def _update_session_phase(self, session_id: str, phase: str, preview: str | None = None):
        """更新会话阶段，并向前端推送阶段变更事件。"""
        session = await get_session(self.db, session_id)
        if session:
            session.phase = phase
            # Parallel completions must not race to rewrite the same sidebar
            # row or count every message again. Finalization also recounts on
            # cancellation/failure. Keep the question visible until synthesis.
            if phase != "proposal":
                session.message_count = await count_messages(self.db, session_id)
            if preview is not None:
                session.preview = preview
            await self.db.flush()
            await self.db.commit()
        emit = StreamHub.publish_completion if phase in ("done", "partial") else StreamHub.put
        await emit(session_id, {"type": "phase", "phase": phase}, run_id=self.run_id)
