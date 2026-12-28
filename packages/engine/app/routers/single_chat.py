"""
单模型聊天 API 路由

提供单个模型对话的 SSE 流式接口，支持会话上下文记忆。
"""
import asyncio
import json
from typing import Annotated
import logging
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.repositories.sessions import (
    get_session, create_message, count_messages, next_round_number,
)
from app.repositories.models import get_model_config
from app.services.discussion.model_client import create_model_client
from app.services.discussion.stream_hub import StreamHub, stream_events
from app.services.discussion.chat_runtime import ChatRuntime
from app.services.projects.context import context_prompt, shared_context_sources
from app.services.discussion.input_context import fit_input, attachment_capacity, generation_capacity
from app.services.discussion.history import load_history, model_history_context, select_history
from app.services.attachments.reading import AttachmentReader
from app.services.projects.memory_candidates import suggest_after_run
from app.repositories.session_titles import queue_title
from app.services.sessions.titles import SessionTitleTasks
from app.models.research import ResearchRun
from app.repositories.research import get_search_settings
from app.services.discussion.runs import create_run, finish_run, begin_run
from app.services.projects.documents import prepare_run_documents
from app.services.discussion.run_requests import prepare_start, start_fingerprint, save_receipt
from app.services.discussion.runtime_config import RuntimeConfig
from app.services.discussion.finalization import Completion, RunFinalizer, close_resource, rollback_safely
from app.services.discussion.budget import RunBudget, BudgetExceeded, capture_budget
from app.services.discussion.task_intent import TaskIntent, task_instructions
from app.services.discussion.prompts import SINGLE_SYSTEM_PROMPT
from app.services.discussion.answer_stream import AnswerStream
from app.services.discussion.model_response import IncompleteModelResponse
from app.services.discussion.errors import describe_error
from app.services.web_search.research import IndependentResearch, ResearchContext, evidence_context, resolve_citations
from app.services.discussion.context import get_context_window

from app.repositories.attachments import resolve as resolve_attachments, bind as bind_attachments, describe
from app.services.attachments.parser import model_message
from app.services.attachments.policy import validate_message_files
from app.services.models.connections import model_runnable
from app.services.models.input_policy import image_token_reserve
from app.repositories.message_edits import EditSource, replacement_attachments, supersede_turn

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chat", tags=["single_chat"])


class SingleChatRequest(BaseModel):
    replace_message_id: str | None = Field(default=None, max_length=36)
    task_intent: TaskIntent | None = None
    model_config = ConfigDict(extra="forbid")
    session_id: str
    model_id: str
    message: str = Field(max_length=100000)
    request_id: UUID | None = None
    web_search: bool = False
    attachment_ids: list[str] = Field(default_factory=list, max_length=6)
    knowledge_base_ids: list[str] | None = Field(default=None, max_length=30)


@router.post("/send", status_code=202)
async def send_single_chat(
    req: SingleChatRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """
    单模型聊天 — 后台异步执行，前端通过 SSE 获取流式结果。

    1. 保存用户消息到会话
    2. 在后台任务中加载模型、拼接历史上下文、调用模型生成回复
    3. 通过 StreamHub + SSE 推送增量内容
    """
    return await accept_single_chat(req, background_tasks, db)


async def accept_single_chat(req: SingleChatRequest, background_tasks: BackgroundTasks, db: AsyncSession,
                             *, source: EditSource | None = None):
    message = req.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="消息不能为空")
    fingerprint = start_fingerprint("single", req, message=message)
    session, source, receipt = await prepare_start(db, req, fingerprint, source)
    if receipt is not None:
        return receipt

    model = await get_model_config(db, req.model_id)
    if not model:
        raise HTTPException(status_code=400, detail="模型不存在")
    if not model_runnable(model):
        detail = "模型已停用" if not model.enabled else "请检查模型 ID、地址和密钥"
        raise HTTPException(status_code=400, detail=detail)

    search_settings = await get_search_settings(db) if req.web_search else None
    attached = await replacement_attachments(db, source, req.attachment_ids)
    runtime = RuntimeConfig.capture([model], search_settings)
    budget = await capture_budget(db, 1, "single", req.web_search)
    validate_message_files(attached, [model], budget)
    await supersede_turn(db, source)
    run = await create_run(db, session, message, "single", {
        "web_search": req.web_search, "model_ids": [req.model_id], "configuration": runtime.audit(), "attachment_ids": req.attachment_ids, "budget": budget,
        **({"knowledge_base_ids": req.knowledge_base_ids} if req.knowledge_base_ids is not None else {}),
        **({"task_intent": req.task_intent} if req.task_intent else {}),
        **({'replaces_message_id': req.replace_message_id} if req.replace_message_id else {}),
    })
    current_round = run.round
    user_msg_data = {
        "session_id": req.session_id,
        "type": "user",
        "content": message,
        "phase": "chat",
        "round": current_round,
    }
    user_msg = await create_message(db, user_msg_data)
    user_msg_id = user_msg.id

    await bind_attachments(db, attached, user_msg)
    await queue_title(db, session, user_msg, runtime.chief_id)
    # 更新会话信息
    session.message_count = await count_messages(db, req.session_id)
    session.preview = message[:100]
    session.phase = "chat"
    session.is_discussing = True
    response = {
        "message": "消息已发送",
        "session_id": req.session_id,
        "user_msg_id": user_msg_id,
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
    ChatRuntime.start(req.session_id, run.id)
    background_tasks.add_task(
        _run_single_chat_background,
        session_id=req.session_id,
        model_id=req.model_id,
        user_message=message,
        user_msg_id=user_msg_id,
        current_round=current_round,
        run_id=run.id,
        runtime=runtime,
    )

    return response


@router.get("/stream/{session_id}")
async def stream_single_chat(session_id: str, request: Request, after: str | None = None,
                             protocol: Annotated[int, Query(ge=1, le=2)] = 1,
                             db: AsyncSession = Depends(get_db)):
    """SSE 流式推送单模型聊天过程。"""
    session = await get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    await StreamHub.restore_session(db, session_id, session.is_discussing)
    await db.close()
    async def sse_generator():
        async for event in stream_events(session_id, after or request.headers.get("last-event-id"), protocol=protocol):
            data = json.dumps(event, ensure_ascii=False)
            event_id = f"id: {event['event_id']}\n" if event.get("event_id") else ""
            yield f"{event_id}data: {data}\n\n"

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def _run_single_chat_background(
    session_id: str,
    model_id: str,
    user_message: str,
    user_msg_id: str,
    current_round: int,
    run_id: str,
    runtime: RuntimeConfig,
):
    """后台任务：单模型聊天生成回复。"""
    from app.core.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        model_client = None
        db_msg = None
        accumulated = ""
        budget = None
        partial_metadata = {}
        terminal_event = None
        status = "failed"
        research = ResearchContext()
        try:
            run = await begin_run(db, run_id)
            await prepare_run_documents(db, run, ChatRuntime.get(session_id, run_id))
            budget = RunBudget(AsyncSessionLocal, run_id, run.options, "single")
            SessionTitleTasks.start(session_id, runtime.model(runtime.chief_id), budget=budget)
            await StreamHub.put(session_id, {"type": "context", "context_snapshot": run.context_snapshot,
                                            "configuration": runtime.audit()}, run_id=run_id)
            model = runtime.model(model_id)
            if not model:
                terminal_event = {"type": "error", "error": "模型不存在"}
                return

            # 加载历史消息作为上下文
            attached = await resolve_attachments(db, run.options.get("attachment_ids", []))
            snapshot = run.context_snapshot or {}
            history = await load_history(db, session_id, current_round, snapshot, question=user_message, current=attached)
            shared_sources = await shared_context_sources(db, run_id)
            # No database connection is needed while waiting on external APIs.
            await db.commit()
            context_window = model.context_window or get_context_window(model.model_name)
            run_date = run.created_at.date()
            system_prompt = SINGLE_SYSTEM_PROMPT + task_instructions(
                run.options.get("task_intent"), stage="chat", run_date=run_date)
            selected_history = select_history(history.messages, model_id, context_window, model=model, current=attached)

            # 创建模型客户端
            model_client = create_model_client(model)
            if run.options.get("web_search"):
                config = runtime.search
                if config is None:
                    raise ValueError("本轮缺少联网搜索配置")
                research = await IndependentResearch(AsyncSessionLocal).collect(
                    run_id=run_id, session_id=session_id, model_id=model_id, model_name=model.name,
                    client=model_client, question=user_message, config=config, token=ChatRuntime.get(session_id, run_id),
                    phase="chat",
                    budget=budget, context_window=context_window, run_date=run_date,
                )
                if research.warning:
                    user_message += "\n" + research.warning

            if shared_sources:
                await StreamHub.put(session_id, {"type": "sources", "sources": shared_sources}, run_id=run_id)
            user_message += context_prompt(snapshot)
            if run.options.get("web_search") and not research.sources:
                user_message += "\n" + ("本轮没有可用的网页证据，不能声称已联网核实。" if shared_sources else evidence_context([]))
            allowance = await budget.allowance(model_id, 'chat')
            image_tokens = image_token_reserve(model) * sum(item.kind == 'image' for item in attached)
            output_limit, input_limit = generation_capacity(
                context_window=context_window, system_prompt=system_prompt, question=user_message,
                image_tokens=image_tokens, desired_output=budget.output_limit(context_window, "chat"),
                allowance=allowance, history=selected_history, has_sources=bool(shared_sources or research.sources),
                requested_prior_documents=history.requested_prior_documents,
                current_documents=sum(file.kind == "document" for file in attached))
            reader = AttachmentReader(AsyncSessionLocal, [model], clients={model.id: model_client}, run_id=run_id)
            reading, reading_stats = await history.prepare_files(AsyncSessionLocal, reader, attached, run.question,
                model, model_client, budget, 'chat', attachment_capacity(context_window=context_window,
                    system_prompt=system_prompt, question=user_message, output=output_limit,
                    image_tokens=image_tokens,
                    max_input_tokens=input_limit, has_sources=bool(shared_sources or research.sources)),
                ChatRuntime.get(session_id, run_id))
            user_message += reading
            user_message, selected_history, visible_sources, context_stats = fit_input(
                context_window=context_window, system_prompt=system_prompt, question=user_message,
                history=history.for_readings(selected_history, reading_stats), sources=shared_sources + research.sources,
                image_tokens=image_tokens,
                image_token_cost=image_token_reserve(model),
                reserved_output_tokens=output_limit,
                max_input_tokens=input_limit,
            )
            selected_history = await history.finalize(AsyncSessionLocal, selected_history, reading_stats, context_stats)
            agent_messages = [model_message(user_message, attached, model=model)]
            model_context = model_history_context(selected_history, model, agent_messages, system_prompt, context_stats)

            # 创建数据库消息占位
            msg_data = {
                "session_id": session_id,
                "type": "ai",
                "model_id": model_id,
                "content": "",
                "phase": "chat",
                "round": current_round,
                "metadata_": {"run_id": run_id, "status": "streaming",
                              "source_ids": [source["id"] for source in visible_sources], "context": context_stats},
            }
            db_msg = await create_message(db, msg_data)
            msg_id = db_msg.id
            await db.commit()

            # 发送 start 事件
            await StreamHub.put(session_id, {
                "type": "start",
                "phase": "chat",
                "model_id": model_id,
                "model_name": model.name,
                "msg_id": msg_id,
                "round": current_round,
                "metadata": db_msg.metadata_,
            }, run_id=run_id)

            from autogen_agentchat.agents import AssistantAgent

            metered_client = budget.wrap(model_client, model_id, "chat", context_window, image_token_reserve(model))
            metered_client.output_limit = output_limit
            agent = AssistantAgent(
                name="assistant_chat",
                model_client=metered_client,
                model_context=model_context,
                system_message=system_prompt,
                reflect_on_tool_use=False,
                model_client_stream=True,
            )

            # 流式生成
            answer_stream = AnswerStream()
            try:
                await answer_stream.collect(agent, agent_messages, ChatRuntime.get(session_id, run_id),
                                            session_id, msg_id, run_id)
            finally:
                accumulated = answer_stream.content
                await metered_client.close_stream()

            content = accumulated.strip()
            if not content:
                from app.services.discussion.model_response import EmptyModelResponse
                raise EmptyModelResponse()

            content, citation_ids, unknown_ids = resolve_citations(content, visible_sources)
            db_msg.metadata_ = {**(db_msg.metadata_ or {}), "status": "complete",
                                "citation_ids": citation_ids, "unverified_citations": unknown_ids}

            # 更新数据库
            db_msg.content = content
            session = await get_session(db, session_id)
            if session:
                session.message_count = await count_messages(db, session_id)
                session.preview = content[:100]
                await db.flush()
            await db.commit()

            await StreamHub.publish_completion(session_id, {
                "type": "complete",
                "msg_id": msg_id,
                "content": content,
                "phase": "chat",
                "model_id": model_id,
                "round": current_round,
                "metadata": db_msg.metadata_,
            }, run_id=run_id)
            status = "partial" if research.warning else "done"
            await suggest_after_run(db, run_id, model_id, ChatRuntime.get(session_id, run_id), runtime_model=model, budget=budget)

            logger.info(f"单模型聊天完成: session={session_id}")

        except asyncio.CancelledError:
            status = "cancelled"
        except Exception as e:
            logger.error("单模型聊天失败: %s", type(e).__name__)
            failure = describe_error(e)
            if db_msg is None and isinstance(e, BudgetExceeded) and budget:
                await budget.record_input_block(model_id, "chat", failure.message)
            if db_msg is not None:
                partial_metadata[db_msg.id] = failure.metadata()
            if isinstance(e, IncompleteModelResponse):
                accumulated = e.content
                if db_msg is not None:
                    partial_metadata[db_msg.id] = {**failure.metadata(), "finish_reason": e.finish_reason}
            terminal_event = {
                "type": "error",
                **failure.metadata(),
            }
        finally:
            # Release model resources before making this session available again.
            try:
                await close_resource(model_client)
            finally:
                if ChatRuntime.get(session_id, run_id).is_cancelled():
                    status = 'cancelled'
                if status == 'cancelled':
                    await SessionTitleTasks.cancel(session_id, run_id)
                ChatRuntime.finish(session_id, run_id)
                await rollback_safely(db)
                partial = {msg_id: accumulated.strip()} if db_msg is not None else {}
                await RunFinalizer.submit(Completion(session_id, run_id, status,
                    terminal_event.get("error") if terminal_event else None, partial, partial_metadata))
