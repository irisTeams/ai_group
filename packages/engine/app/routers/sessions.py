"""
会话管理 API 路由 - 接入 MySQL
"""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.repositories.session_titles import mark_title_manual, title_snapshots
from app.repositories.research import session_research
from app.services.discussion.run_requests import lock_session
from app.models.memory import SessionContextInput
from app.repositories.memory import session_context, set_session_context
from app.repositories.sessions import (
    list_sessions, get_session, create_session, has_active_discussion,
    update_session, delete_session,
    list_messages, create_message, count_messages, round_window,
    set_session_models, get_session_models,
    next_round_number,
)
from app.models.session import (
    SessionCreate, SessionUpdate, SessionResponse,
    MessageCreate, MessageResponse,
)

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


@router.get("/activity")
async def workspace_activity(db: AsyncSession = Depends(get_db)):
    """Check all windows without loading conversation titles, messages or model settings."""
    return JSONResponse({"active": await has_active_discussion(db)}, headers={"Cache-Control": "no-store"})


@router.get("/")
async def api_list_sessions(db: AsyncSession = Depends(get_db)):
    sessions = await list_sessions(db)
    return {"items": [{
        "id": s.id, "title": s.title, "preview": s.preview, "title_status": s.title_status,
        "phase": s.phase, "message_count": s.message_count,
        "is_discussing": s.is_discussing,
        "project_id": s.project_id,
        "created_at": s.created_at.isoformat(),
        "updated_at": s.updated_at.isoformat(),
    } for s in sessions], "total": len(sessions)}


@router.post("/", status_code=201)
async def api_create_session(data: SessionCreate, db: AsyncSession = Depends(get_db)):
    session_data = {
        "title": data.title,
        "phase": "idle",
        "model_ids": [],
        "message_count": 0,
    }
    session = await create_session(db, session_data)
    context = await set_session_context(db, session.id, SessionContextInput(
        project_id=data.project_id, use_memory=data.use_memory, recall_history=data.recall_history))

    # 设置关联模型
    if data.model_ids:
        await set_session_models(db, session.id, data.model_ids, data.chief_judge_id)
        session.model_ids = data.model_ids
        session.chief_judge_id = data.chief_judge_id
        await db.flush()

    return {
        "id": session.id,
        "title": session.title,
        "project_id": context["project_id"], "context": context,
        "phase": session.phase,
        "model_ids": data.model_ids,
        "chief_judge_id": data.chief_judge_id,
        "message_count": 0,
        "created_at": session.created_at.isoformat(),
        "message": "会话创建成功",
    }


@router.get("/title-updates")
async def api_title_updates(session_ids: list[str] = Query(min_length=1, max_length=100),
                            db: AsyncSession = Depends(get_db)):
    return {"items": list((await title_snapshots(db, session_ids)).values())}


@router.get("/{session_id}")
async def api_get_session(session_id: str, db: AsyncSession = Depends(get_db),
                          round_limit: Annotated[int | None, Query(ge=1, le=50)] = None,
                          before_round: Annotated[int | None, Query(ge=1)] = None):
    session = await get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    if before_round is not None and round_limit is None:
        raise HTTPException(400, "翻页需要提供每页轮数")
    rounds = None
    if round_limit is not None:
        rounds, remaining = await round_window(db, session_id, round_limit, before_round)
    messages = await list_messages(db, session_id, rounds=rounds)
    context = await session_context(db, session_id)

    result = {
        "id": session.id,
        "title": session.title,
        "preview": session.preview,
        "project_id": context["project_id"], "context": context,
        "phase": session.phase,
        "model_ids": session.model_ids if isinstance(session.model_ids, list) else [],
        "chief_judge_id": session.chief_judge_id,
        "is_discussing": session.is_discussing,
        "message_count": session.message_count,
        "created_at": session.created_at.isoformat(),
        "updated_at": session.updated_at.isoformat(),
        "messages": [{
            "id": m.id, "session_id": m.session_id,
            "type": m.type, "model_id": m.model_id,
            "content": m.content, "phase": m.phase,
            "reply_to": m.reply_to,
            "round": getattr(m, "round", 1),
            "metadata": m.metadata_ or {},
            "created_at": m.created_at.isoformat(),
        } for m in messages],
    }
    if rounds is not None:
        # Use identical keys for answers, search traces, usage and citations. A
        # message-only page followed by an unbounded evidence request is still O(history).
        result["timeline"] = {"remaining": remaining,
                              "research": await session_research(db, session_id, rounds=rounds)}
        return JSONResponse(result)
    return result


@router.put("/{session_id}")
async def api_update_session(session_id: str, data: SessionUpdate,
                             db: AsyncSession = Depends(get_db)):
    payload = data.model_dump(exclude_unset=True)
    model_ids = payload.pop("model_ids", None)
    chief_judge_id = payload.pop("chief_judge_id", None)

    if payload.get("title") is not None:
        await lock_session(db, session_id)
        await mark_title_manual(db, session_id)
    session = await update_session(db, session_id, payload)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    if model_ids is not None:
        await set_session_models(db, session_id, model_ids, chief_judge_id if chief_judge_id is not None else session.chief_judge_id)
    elif chief_judge_id is not None:
        existing_ids = session.model_ids
        if isinstance(existing_ids, str):
            import json
            existing_ids = json.loads(existing_ids)
        await set_session_models(db, session_id, existing_ids, chief_judge_id)

    return {
        "id": session.id,
        "title": session.title,
        "preview": session.preview,
        "phase": session.phase,
        "model_ids": session.model_ids if isinstance(session.model_ids, list) else [],
        "chief_judge_id": session.chief_judge_id,
        "is_discussing": session.is_discussing,
        "message_count": session.message_count,
        "created_at": session.created_at.isoformat(),
        "updated_at": session.updated_at.isoformat(),
        "message": "更新成功",
    }


@router.delete("/{session_id}")
async def api_delete_session(session_id: str, db: AsyncSession = Depends(get_db)):
    from app.services.discussion.run_requests import lock_session
    from app.services.discussion.stream_hub import StreamHub
    session = await lock_session(db, session_id)
    if session.is_discussing:
        raise HTTPException(status_code=409, detail="正在保存本轮结果，请停止并等待完成后删除会话")
    ok = await delete_session(db, session_id)
    if not ok:
        raise HTTPException(status_code=404, detail="会话不存在")
    StreamHub.remove_session(session_id)
    return {"message": "删除成功"}


# ── 消息 ──

@router.post("/{session_id}/messages", status_code=201)
async def api_add_message(session_id: str, data: MessageCreate,
                          db: AsyncSession = Depends(get_db)):
    session = await get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    msg_data = {
        "session_id": session_id,
        "type": data.type,
        "model_id": data.model_id,
        "content": data.content,
        "phase": data.phase,
        "reply_to": data.reply_to,
        "round": data.round or await next_round_number(db, session_id),
    }
    msg = await create_message(db, msg_data)

    # 更新会话信息
    session.message_count = await count_messages(db, session_id)
    session.preview = data.content[:100] if data.content else ""
    session.phase = data.phase if data.phase != "idle" else session.phase
    await db.flush()

    return {
        "id": msg.id,
        "session_id": msg.session_id,
        "type": msg.type,
        "model_id": msg.model_id,
        "content": msg.content,
        "phase": msg.phase,
        "reply_to": msg.reply_to,
        "round": msg.round,
        "created_at": msg.created_at.isoformat(),
    }


@router.get("/{session_id}/messages")
async def api_list_messages(session_id: str, db: AsyncSession = Depends(get_db)):
    session = await get_session(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    messages = await list_messages(db, session_id)
    return {"items": [{
        "id": m.id, "session_id": m.session_id,
        "type": m.type, "model_id": m.model_id,
        "content": m.content, "phase": m.phase,
        "reply_to": m.reply_to,
        "round": getattr(m, "round", 1),
        "created_at": m.created_at.isoformat(),
    } for m in messages], "total": len(messages)}
