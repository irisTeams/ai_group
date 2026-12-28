"""Project-scoped, user-controlled memory and versioned decisions."""
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint

from app.core.database import Base
from app.models.orm import gen_uuid


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Project(Base):
    __tablename__ = "projects"
    id = Column(String(36), primary_key=True, default=gen_uuid)
    name = Column(String(100), nullable=False)
    profile = Column(JSON, nullable=False, default=dict)
    version = Column(Integer, nullable=False, default=1)
    include_personal = Column(Boolean, nullable=False, default=True)
    allow_web_search = Column(Boolean, nullable=False, default=True)
    allowed_model_ids = Column(JSON, nullable=False, default=list)
    knowledge_base_ids = Column(JSON, nullable=False, default=list)
    archived = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow)


class ProjectSession(Base):
    __tablename__ = "project_sessions"
    session_id = Column(String(36), ForeignKey("sessions.id", ondelete="CASCADE"), primary_key=True)
    project_id = Column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    use_memory = Column(Boolean, nullable=False, default=True)
    recall_history = Column(Boolean, nullable=False, default=True)


class MemorySettings(Base):
    __tablename__ = "memory_settings"
    id = Column(String(36), primary_key=True, default="default")
    enabled = Column(Boolean, nullable=False, default=True)
    recall_history = Column(Boolean, nullable=False, default=True)
    suggest_after_run = Column(Boolean, nullable=False, default=True)
    capture_policy_version = Column(Integer, nullable=False, default=1, server_default="1")


class MemoryItem(Base):
    __tablename__ = "memory_items"
    id = Column(String(36), primary_key=True, default=gen_uuid)
    scope_key = Column(String(36), nullable=False, index=True)  # personal, or a project ID
    topic = Column(String(100), nullable=False)
    active_topic = Column(String(100), nullable=True)
    kind = Column(String(20), nullable=False, default="fact")
    content = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, default="candidate")
    version = Column(Integer, nullable=False, default=1)
    sources = Column(JSON, nullable=False, default=list)
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow)
    __table_args__ = (UniqueConstraint("scope_key", "active_topic", name="uk_memory_active_topic"),)


class MemorySuppression(Base):
    """Exclude source rounds from future recall after correction or forgetting."""
    __tablename__ = "memory_suppressions"
    id = Column(String(36), primary_key=True, default=gen_uuid)
    scope_key = Column(String(36), nullable=False, index=True)
    session_id = Column(String(36), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False)
    round = Column(Integer, nullable=False)
    __table_args__ = (UniqueConstraint("scope_key", "session_id", "round", name="uk_memory_suppression"),)


class Decision(Base):
    __tablename__ = "project_decisions"
    id = Column(String(36), primary_key=True, default=gen_uuid)
    project_id = Column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(160), nullable=False)
    payload = Column(JSON, nullable=False, default=dict)
    version = Column(Integer, nullable=False, default=1)
    status = Column(String(20), nullable=False, default="active")
    sources = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow)


class RecordVersion(Base):
    __tablename__ = "record_versions"
    id = Column(String(36), primary_key=True, default=gen_uuid)
    entity_type = Column(String(20), nullable=False)
    entity_id = Column(String(36), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    snapshot = Column(JSON, nullable=False)
    reason = Column(String(500), nullable=False, default="用户保存")
    created_at = Column(DateTime, nullable=False, default=utcnow)
    __table_args__ = (UniqueConstraint("entity_type", "entity_id", "version", name="uk_record_version"),)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProjectProfile(Input):
    goal: str = Field(default="", max_length=1800)
    background: str = Field(default="", max_length=1800)
    constraints: str = Field(default="", max_length=2500)
    options: str = Field(default="", max_length=1000)
    unknowns: str = Field(default="", max_length=1000)
    deadline: str = Field(default="", max_length=100)


class ProjectInput(Input):
    name: str = Field(min_length=1, max_length=100)
    profile: ProjectProfile = Field(default_factory=ProjectProfile)
    include_personal: bool = True
    allow_web_search: bool = True
    allowed_model_ids: list[str] = Field(default_factory=list, max_length=30)
    knowledge_base_ids: list[str] = Field(default_factory=list, max_length=30)
    archived: bool = False
    expected_version: int | None = Field(default=None, ge=1)


class SessionContextInput(Input):
    project_id: str | None = None
    use_memory: bool = True
    recall_history: bool = True


class MemorySettingsInput(Input):
    enabled: bool = True
    recall_history: bool = True
    suggest_after_run: bool = True


class MemoryInput(Input):
    scope_key: str = Field(default="personal", min_length=1, max_length=36)
    topic: str = Field(min_length=1, max_length=100)
    kind: Literal["fact", "constraint", "preference", "progress", "note"] = "fact"
    content: str = Field(min_length=1, max_length=1500)
    status: Literal["candidate", "confirmed"] = "confirmed"
    source_message_ids: list[str] = Field(default_factory=list, max_length=20)
    expires_at: datetime | None = None

    @field_validator("expires_at")
    @classmethod
    def normalize_expiration(cls, value):
        if value and value.tzinfo:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value


class MemoryUpdate(MemoryInput):
    expected_version: int = Field(ge=1)


class ConfirmMemory(Input):
    expected_version: int = Field(ge=1)
    replace_id: str | None = None
    replace_version: int | None = Field(default=None, ge=1)


class VersionInput(Input):
    expected_version: int = Field(ge=1)


class RestoreInput(VersionInput):
    restore_version: int = Field(ge=1)


class MilestoneInput(Input):
    id: str = Field(default_factory=gen_uuid, max_length=36)
    title: str = Field(min_length=1, max_length=160)
    due_date: str = Field(default="", max_length=30)
    status: Literal["todo", "doing", "done", "dropped"] = "todo"
    progress: str = Field(default="", max_length=500)


class DecisionInput(Input):
    title: str = Field(min_length=1, max_length=160)
    choice: str = Field(min_length=1, max_length=2000)
    rationale: str = Field(default="", max_length=2000)
    alternatives: str = Field(default="", max_length=1500)
    objections: str = Field(default="", max_length=1500)
    review_condition: str = Field(default="", max_length=1000)
    review_date: str = Field(default="", max_length=30)
    milestones: list[MilestoneInput] = Field(default_factory=list, max_length=30)
    status: Literal["active", "revisit", "completed", "archived"] = "active"
    source_message_ids: list[str] = Field(default_factory=list, max_length=20)
    expected_version: int | None = Field(default=None, ge=1)


class ExtractMemories(Input):
    session_id: str
    model_id: str
    round: int | None = Field(default=None, ge=1)
