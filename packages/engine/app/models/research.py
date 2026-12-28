"""Persistent research configuration, runs and independently collected evidence."""
from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint

from app.core.database import Base
from app.core.workspace_keys import ApiKey
from app.models.orm import gen_uuid
from app.models.web_search import DEEPSEEK_BASE


class SearchConfig(Base):
    __tablename__ = "search_configs"

    id = Column(String(36), primary_key=True, default="default")
    provider = Column(String(32), nullable=False, default="deepseek")
    api_base = Column(String(512), nullable=False, default=DEEPSEEK_BASE)
    api_key = Column(ApiKey(), nullable=False, default="")
    enabled = Column(Boolean, nullable=False, default=False)
    search_engine = Column(String(64), nullable=False, default="search")
    max_queries_per_model = Column(Integer, nullable=False, default=2)
    max_results = Column(Integer, nullable=False, default=5)
    timeout_seconds = Column(Integer, nullable=False, default=20)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class ResearchRun(Base):
    __tablename__ = "research_runs"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    session_id = Column(String(36), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    round = Column(Integer, nullable=False)
    mode = Column(String(20), nullable=False, default="discussion")
    status = Column(String(20), nullable=False, default="queued")
    question = Column(Text, nullable=False)
    options = Column(JSON, nullable=False, default=dict)
    context_snapshot = Column(JSON, nullable=False, default=dict)
    stats = Column(JSON, nullable=False, default=dict)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    finished_at = Column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint("session_id", "round", name="uk_research_run_round"),)


class RunRequest(Base):
    __tablename__ = "run_requests"

    session_id = Column(String(36), ForeignKey("sessions.id", ondelete="CASCADE"), primary_key=True)
    request_id = Column(String(36), primary_key=True)
    run_id = Column(String(36), ForeignKey("research_runs.id", ondelete="CASCADE"), nullable=False)
    fingerprint = Column(String(64), nullable=False)
    response = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class RunEvent(Base):
    __tablename__ = "run_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String(36), ForeignKey("research_runs.id", ondelete="CASCADE"), nullable=False)
    sequence = Column(Integer, nullable=False)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    __table_args__ = (UniqueConstraint("run_id", "sequence", name="uk_run_event_sequence"),)


class SearchTrace(Base):
    __tablename__ = "search_traces"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    run_id = Column(String(36), ForeignKey("research_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    model_id = Column(String(36), nullable=False)
    message_id = Column(String(36), nullable=True)
    phase = Column(String(20), nullable=False, default="proposal")
    query = Column(String(500), nullable=False)
    provider = Column(String(32), nullable=False)
    status = Column(String(20), nullable=False, default="searching")
    error = Column(String(500), nullable=True)
    result_count = Column(Integer, nullable=False, default=0)
    elapsed_ms = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    finished_at = Column(DateTime, nullable=True)


class EvidenceItem(Base):
    __tablename__ = "evidence_items"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    run_id = Column(String(36), ForeignKey("research_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    search_id = Column(String(36), ForeignKey("search_traces.id", ondelete="CASCADE"), nullable=True)
    model_id = Column(String(36), nullable=False)
    kind = Column(String(20), nullable=False, default="web")
    title = Column(String(500), nullable=False)
    url = Column(Text, nullable=False, default="")
    excerpt = Column(Text, nullable=False)
    published_at = Column(String(100), nullable=True)
    retrieved_at = Column(DateTime, nullable=False, default=datetime.now)
    content_hash = Column(String(64), nullable=False)
    locator = Column(JSON, nullable=False, default=dict)

    __table_args__ = (Index("idx_evidence_run_model", "run_id", "model_id"),)
