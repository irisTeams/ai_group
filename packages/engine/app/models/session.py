"""
会话相关 Pydantic 模型
"""
from pydantic import BaseModel, Field
from typing import Optional
from datetime import datetime


class SessionCreate(BaseModel):
    title: str = "新讨论"
    model_ids: list[str] = Field(default_factory=list)
    chief_judge_id: Optional[str] = None
    project_id: Optional[str] = None
    use_memory: bool = True
    recall_history: bool = True


class SessionUpdate(BaseModel):
    title: Optional[str] = None
    phase: Optional[str] = None
    preview: Optional[str] = None
    model_ids: Optional[list[str]] = None
    chief_judge_id: Optional[str] = None
    is_discussing: Optional[bool] = None


class SessionResponse(BaseModel):
    id: str
    title: str
    preview: str
    phase: str
    model_ids: list
    chief_judge_id: Optional[str] = None
    message_count: int
    created_at: datetime
    updated_at: datetime


class MessageCreate(BaseModel):
    type: str = "user"
    model_id: Optional[str] = None
    content: str
    phase: str = "idle"
    reply_to: Optional[str] = None
    round: Optional[int] = None


class MessageResponse(BaseModel):
    id: str
    session_id: str
    type: str
    model_id: Optional[str] = None
    content: str
    phase: str
    reply_to: Optional[str] = None
    round: int = 1
    created_at: datetime
