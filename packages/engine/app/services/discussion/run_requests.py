"""Persist start receipts in the same transaction as the user message and run."""
import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import select

from app.models.orm import Session
from app.models.research import RunRequest, ResearchRun
from app.repositories.message_edits import EditSource, edit_source


async def lock_session(db, session_id: str):
    session = await db.scalar(select(Session).where(Session.id == session_id)
                              .with_for_update().execution_options(populate_existing=True))
    if session is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return session


def request_fingerprint(mode: str, payload: dict) -> str:
    encoded = json.dumps({"mode": mode, **payload}, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def start_fingerprint(mode: str, request, **normalized) -> str:
    """Keep old receipts valid. An explicit empty document selection is significant."""
    exclude = {"request_id"}
    exclude.update(key for key in ("replace_message_id", "task_intent", "knowledge_base_ids")
                   if getattr(request, key) is None)
    if mode == "discussion" and request.chief_judge_id is None:
        exclude.add("chief_judge_id")
    if not request.attachment_ids:
        exclude.add("attachment_ids")
    return request_fingerprint(mode, {**request.model_dump(mode="json", exclude=exclude), **normalized})


def require_idle(session: Session) -> None:
    if session.is_discussing:
        raise HTTPException(status_code=409, detail="当前会话正在生成，请先停止或等待完成")


async def prepare_start(db, request, fingerprint: str, source: EditSource | None = None):
    # MySQL's session row serializes both routes and same-key retries. The locking
    # read also sees a receipt committed by the request that we waited behind.
    session = source.session if source else await lock_session(db, request.session_id)
    if request.request_id:
        receipt = await db.scalar(select(RunRequest).where(
            RunRequest.session_id == session.id, RunRequest.request_id == str(request.request_id))
            .with_for_update())
        if receipt:
            if receipt.fingerprint != fingerprint:
                raise HTTPException(status_code=409, detail="此请求标识已用于其他内容，请重新发起")
            saved = await db.get(ResearchRun, receipt.run_id)
            if saved and saved.options.get('superseded'):
                raise HTTPException(409, detail="这条消息已被编辑替换，请刷新会话")
            return session, None, dict(receipt.response)
    require_idle(session)
    if request.replace_message_id and source is None:
        source = await edit_source(db, session, request.replace_message_id)
    return session, source, None


def save_receipt(db, request_id, fingerprint: str, response: dict):
    if request_id:
        db.add(RunRequest(session_id=response["session_id"], request_id=str(request_id),
                          run_id=response["run_id"], fingerprint=fingerprint, response=response))
