"""One durable title job per session; credentials stay in the runtime snapshot."""
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String

from app.core.database import Base


class SessionTitleJob(Base):
    __tablename__ = "session_title_jobs"

    session_id = Column(String(36), ForeignKey("sessions.id", ondelete="CASCADE"), primary_key=True)
    question_id = Column(String(36), nullable=True)
    model_id = Column(String(36), nullable=True)
    status = Column(String(16), nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)
