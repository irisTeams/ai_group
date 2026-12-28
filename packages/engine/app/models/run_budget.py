"""Workspace defaults and a durable, credential-free ledger of external calls."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String

from app.core.database import Base
from app.models.orm import gen_uuid


class BudgetLimits(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)
    enforce_limits: bool = False
    max_model_calls: int = Field(default=40, ge=1, le=256)
    max_search_calls: int = Field(default=12, ge=0, le=120)
    max_total_tokens: int = Field(default=300000, ge=2000, le=5000000)
    max_output_tokens: int = Field(default=16384, ge=256, le=131072)
    max_response_models: int = Field(default=6, ge=0, le=6)


class BudgetSettings(Base):
    __tablename__ = "budget_settings"
    id = Column(String(36), primary_key=True, default="default")
    # Existing explicitly saved budgets remain enabled. New settings use the API default.
    enforce_limits = Column(Boolean, nullable=False, default=True)
    max_model_calls = Column(Integer, nullable=False, default=40)
    max_search_calls = Column(Integer, nullable=False, default=12)
    max_total_tokens = Column(Integer, nullable=False, default=200000)
    max_output_tokens = Column(Integer, nullable=False, default=8192)
    max_response_models = Column(Integer, nullable=False, default=3)


class RunUsage(Base):
    __tablename__ = "run_usage"
    id = Column(String(36), primary_key=True, default=gen_uuid)
    run_id = Column(String(36), ForeignKey("research_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    model_id = Column(String(36), nullable=False)
    kind = Column(String(16), nullable=False)
    phase = Column(String(24), nullable=False)
    status = Column(String(20), nullable=False, default="running")
    estimated_input_tokens = Column(Integer, nullable=False, default=0)
    output_limit = Column(Integer, nullable=False, default=0)
    input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    elapsed_ms = Column(Integer, nullable=True)
    reason = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    finished_at = Column(DateTime, nullable=True)
