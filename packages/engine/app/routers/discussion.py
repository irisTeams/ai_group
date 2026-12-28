"""
讨论触发 API 路由

接收用户问题，异步执行 AutoGen 三阶段讨论。
"""
import asyncio
import json
from typing import Annotated
import logging
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Request, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.repositories.sessions import get_session, create_message, count_messages, next_round_number
from app.services.discussion.debate_service import DiscussionService
from app.services.discussion.stream_hub import StreamHub, stream_events
from app.models.research import ResearchRun
from app.repositories.research import get_search_settings
from app.services.discussion.runs import create_run, finish_run, begin_run
from app.services.projects.documents import prepare_run_documents
from app.services.discussion.run_requests import prepare_start, start_fingerprint, save_receipt
from app.services.discussion.runtime_config import RuntimeConfig
from app.services.discussion.finalization import Completion, RunFinalizer, close_resource, rollback_safely
from app.services.discussion.budget import RunBudget, BudgetExceeded, capture_budget
from app.services.discussion.task_intent import TaskIntent
from app.services.projects.memory_candidates import suggest_after_run
from app.repositories.session_titles import queue_title
from app.services.sessions.titles import SessionTitleTasks

from app.repositories.attachments import bind as bind_attachments, describe
from app.repositories.message_edits import EditSource, replacement_attachments, supersede_turn
from app.repositories.models import get_participant_configs
from app.services.attachments.policy import validate_message_files
from app.services.models.connections import model_runnable

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/discussion", tags=["discussion"])


class DiscussionRequest(BaseModel):
    replace_message_id: str | None = Field(default=None, max_length=36)
    task_intent: TaskIntent | None = None
    model_config = ConfigDict(extra="forbid")
    chief_judge_id: str | None = Field(default=None, min_length=1, max_length=36)
    model_ids: list[str] | None = Field(default=None, max_length=30)
    question: str = Field(max_length=100000)
    request_id: UUID | None = None
    session_id: str
    web_search: bool = False
    attachment_ids: list[str] = Field(default_factory=list, max_length=6)
    knowledge_base_ids: list[str] | None = Field(default=None, max_length=30)
    max_response_models: int | None = Field(default=None, ge=0, le=6)


@router.post("/start", status_code=202)
async def start_discussion(
    req: DiscussionRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """
    受理讨论并保存本轮的模型、资料范围和预算。使用返回的流地址接收独立分析、
    交叉审阅、可选的作者回应和综合建议。重复提交相同请求标识时返回原回执。
    """
    return await accept_discussion(req, background_tasks, db)


async def accept_discussion(req: DiscussionRequest, background_tasks: BackgroundTasks, db: AsyncSession,
                            *, source: EditSource | None = None):
    question = req.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")
    fingerprint = start_fingerprint("discussion", req, question=question)
    session, source, receipt = await prepare_start(db, req, fingerprint, source)
    if receipt is not None:
        return receipt

    model_ids = req.model_ids if req.model_ids is not None else session.model_ids
    if isinstance(model_ids, str):
        model_ids = json.loads(model_ids)
    if not model_ids:
        raise HTTPException(status_code=400, detail="请先为会话配置参与模型")

    # A selected model must be runnable; never silently change the participant set.
    valid_ids = list(dict.fromkeys(model_ids))
    participants = await get_participant_configs(db, valid_ids)
    selected_models = []
    for mid in valid_ids:
        model = participants.get(mid)
        if not model:
            raise HTTPException(status_code=400, detail="参与模型已移除，请重新选择")
        if not model_runnable(model):
            raise HTTPException(status_code=400, detail=f"模型“{model.name}”不可用，请检查启用状态、模型 ID、地址和密钥")
        selected_models.append(model)

    search_settings = await get_search_settings(db) if req.web_search else None
    attached = await replacement_attachments(db, source, req.attachment_ids)
    if req.chief_judge_id and req.chief_judge_id not in valid_ids:
        raise HTTPException(400, detail="汇总模型必须参与本轮讨论")
    chief_id = req.chief_judge_id or session.chief_judge_id
    if source:
        previous = source.run.options
        chief_id = previous.get('chief_judge_id') or (previous.get('configuration') or {}).get('chief_id')
    runtime = RuntimeConfig.capture(selected_models, search_settings, chief_id)
    budget = await capture_budget(db, len(valid_ids), "discussion", req.web_search, req.max_response_models)
    validate_message_files(attached, selected_models, budget)
    await supersede_turn(db, source)
    run = await create_run(db, session, question, "discussion", {
        "web_search": req.web_search, "model_ids": valid_ids, "chief_judge_id": runtime.chief_id,
        "configuration": runtime.audit(), "attachment_ids": req.attachment_ids,
        **({"knowledge_base_ids": req.knowledge_base_ids} if req.knowledge_base_ids is not None else {}),
        **({"task_intent": req.task_intent} if req.task_intent else {}),
        **({'replaces_message_id': req.replace_message_id} if req.replace_message_id else {}),
        "max_response_models": budget["response_limit"], "budget": budget,
    })
    from app.repositories.sessions import set_session_models
    await set_session_models(db, req.session_id, valid_ids, chief_id if chief_id in valid_ids else None)
    current_round = run.round
    user_msg = await create_message(db, {
        "session_id": req.session_id,
        "type": "user",
        "content": question,
        "phase": "idle",
        "round": current_round,
    })

    await bind_attachments(db, attached, user_msg)
    await queue_title(db, session, user_msg, runtime.chief_id)
    session.message_count = await count_messages(db, req.session_id)
    session.preview = question[:100]
    session.phase = "proposal"
    session.is_discussing = True
    response = {
        "message": "讨论已启动",
        "session_id": req.session_id,
        "phase": "proposal",
        "round": current_round,
        "run_id": run.id,
        "user_msg": {
            "id": user_msg.id,
            "session_id": user_msg.session_id,
            "type": user_msg.type,
            "model_id": user_msg.model_id,
            "content": user_msg.content,
            "metadata": {"attachments": [describe(item) for item in attached]} if attached else None,
            "phase": user_msg.phase,
            "reply_to": user_msg.reply_to,
            "round": user_msg.round,
            "created_at": user_msg.created_at.isoformat(),
        },
    }
    save_receipt(db, req.request_id, fingerprint, response)
    await db.commit()
    StreamHub.reset_session(req.session_id, run.id)
    DiscussionService.clear_cancelled(req.session_id, run.id)

    # 后台执行讨论
    background_tasks.add_task(run_discussion_background, req.session_id, question, current_round, run.id, runtime)

    return response


@router.get("/status/{session_id}")
async def check_discussion_status(session_id: str, db: AsyncSession = Depends(get_db)):
    """检查讨论当前状态"""
    session = await get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {
        "session_id": session_id,
        "phase": session.phase,
        "message_count": session.message_count,
    }


async def _sse_generator(session_id: str, after: str | None = None, protocol: int = 1):
    """将 StreamHub 事件格式化为 SSE 数据流。"""
    async for event in stream_events(session_id, after, protocol=protocol):
        data = json.dumps(event, ensure_ascii=False)
        event_id = f"id: {event['event_id']}\n" if event.get("event_id") else ""
        yield f"{event_id}data: {data}\n\n"


@router.get("/stream/{session_id}")
async def stream_discussion(session_id: str, request: Request, after: str | None = None,
                            protocol: Annotated[int, Query(ge=1, le=2)] = 1,
                            db: AsyncSession = Depends(get_db)):
    """SSE 流式推送讨论过程。"""
    session = await get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    await StreamHub.restore_session(db, session_id, session.is_discussing)
    # The stream owns short-lived replay sessions; its HTTP dependency must not
    # hold a connection for the duration of a listener (or during disconnect).
    await db.close()
    return StreamingResponse(
        _sse_generator(session_id, after or request.headers.get("last-event-id"), protocol),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def run_discussion_background(session_id: str, question: str, current_round: int, run_id: str,
                                    runtime: RuntimeConfig):
    """
    后台执行讨论（独立数据库会话）。
    """
    from app.core.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        service = None
        status, error = "failed", None
        try:
            session = await get_session(db, session_id)
            if not session:
                logger.error(f"会话不存在: {session_id}")
                StreamHub.close_session(session_id, run_id=run_id)
                return

            run = await begin_run(db, run_id)
            from autogen_core import CancellationToken
            retrieval_token = CancellationToken()
            DiscussionService._register_token(session_id, retrieval_token, run_id)
            try:
                await prepare_run_documents(db, run, retrieval_token)
            finally:
                DiscussionService._unregister_token(session_id, retrieval_token, run_id)
            budget = RunBudget(AsyncSessionLocal, run_id, run.options)
            SessionTitleTasks.start(session_id, runtime.model(runtime.chief_id), budget=budget)
            await StreamHub.put(session_id, {"type": "context", "context_snapshot": run.context_snapshot,
                                            "configuration": runtime.audit()}, run_id=run_id)
            service = DiscussionService(db, run_id, bool(run.options.get("web_search")), runtime, budget=budget)
            status = await service.run_discussion(session_id, question, current_round=current_round)
            if status in ("done", "partial") and (session_id, run_id) not in DiscussionService._cancelled_sessions:
                from autogen_core import CancellationToken
                token = CancellationToken()
                DiscussionService._register_token(session_id, token, run_id)
                try:
                    await suggest_after_run(db, run_id, service._chief_judge_id, token,
                                            runtime_model=runtime.model(service._chief_judge_id), budget=budget)
                finally:
                    DiscussionService._unregister_token(session_id, token, run_id)
            if (session_id, run_id) in DiscussionService._cancelled_sessions:
                status = "cancelled"
            status = status or "cancelled"
        except asyncio.CancelledError:
            status = "cancelled"
        except Exception as e:
            logger.error("讨论执行失败: %s", type(e).__name__)
            error = str(e) if isinstance(e, BudgetExceeded) else "讨论未完成。已保存可用的模型输出，请检查模型连接和搜索设置后重试。"
        finally:
            try:
                await close_resource(service, timeout=5)
            finally:
                if (session_id, run_id) in DiscussionService._cancelled_sessions:
                    status = 'cancelled'
                if status == 'cancelled':
                    await SessionTitleTasks.cancel(session_id, run_id)
                DiscussionService.clear_cancelled(session_id, run_id)
                await rollback_safely(db)
                await RunFinalizer.submit(Completion(session_id, run_id, status, error,
                    dict(service._partial_messages) if service else {}))
