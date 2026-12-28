"""Edit-and-resend uses the same atomic acceptance and idempotency as normal sends."""
from uuid import UUID
from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.repositories.message_edits import edit_source
from app.services.discussion.run_requests import lock_session

router = APIRouter(prefix='/api/sessions', tags=['sessions'])


class EditMessageRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    content: str = Field(min_length=1, max_length=100000)
    request_id: UUID


@router.post('/{session_id}/messages/{message_id}/resend', status_code=202)
async def edit_and_resend(session_id: str, message_id: str, req: EditMessageRequest,
                          background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    session = await lock_session(db, session_id)
    source = await edit_source(db, session, message_id)
    options = source.run.options
    common = dict(session_id=session_id, request_id=req.request_id, replace_message_id=message_id,
        web_search=options.get('web_search', False), task_intent=options.get('task_intent'),
        knowledge_base_ids=options.get('knowledge_base_ids'),
        attachment_ids=source.attachment_ids)
    if source.run.mode == 'single':
        from app.routers.single_chat import SingleChatRequest, accept_single_chat
        request = SingleChatRequest(**common, model_id=options['model_ids'][0], message=req.content)
        return await accept_single_chat(request, background_tasks, db, source=source)
    from app.routers.discussion import DiscussionRequest, accept_discussion
    request = DiscussionRequest(**common, model_ids=options['model_ids'], question=req.content,
                                max_response_models=options.get('max_response_models'))
    return await accept_discussion(request, background_tasks, db, source=source)
