"""Durable ingestion state and immutable original bytes for explicit retries."""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, LargeBinary, String, Text
from sqlalchemy.dialects.mysql import MEDIUMBLOB
from app.core.database import Base
from app.models.memory import utcnow


class DocumentIndex(Base):
    __tablename__ = "document_indexes"

    doc_id = Column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    source = Column(LargeBinary().with_variant(MEDIUMBLOB(), "mysql"), nullable=False)
    content_hash = Column(String(64), nullable=False)
    version = Column(Integer, nullable=False, default=1)
    stage = Column(String(24), nullable=False, default="queued")
    chunk_tokens = Column(Integer, nullable=False, default=512)
    metadata_ = Column("metadata", JSON, nullable=False, default=dict)
    embedding = Column(JSON, nullable=False, default=dict)
    error = Column(Text, nullable=False, default="")
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
