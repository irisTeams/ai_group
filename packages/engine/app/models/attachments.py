"""Chat files are local workspace data, separate from the knowledge library."""
from datetime import datetime
from sqlalchemy import Column, DateTime, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.dialects.mysql import LONGBLOB, LONGTEXT
from app.core.database import Base
from app.models.orm import gen_uuid


class ChatAttachment(Base):
    __tablename__ = "chat_attachments"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    message_id = Column(String(36), ForeignKey("session_messages.id", ondelete="CASCADE"), nullable=True, index=True)
    filename = Column(String(400), nullable=False)
    kind = Column(String(16), nullable=False)
    mime_type = Column(String(100), nullable=False)
    size = Column(Integer, nullable=False)
    data = Column(LargeBinary().with_variant(LONGBLOB, "mysql"), nullable=False)
    text = Column(Text().with_variant(LONGTEXT, "mysql"), nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class AttachmentIndex(Base):
    __tablename__ = 'attachment_indexes'

    attachment_id = Column(String(36), ForeignKey('chat_attachments.id', ondelete='CASCADE'), primary_key=True)
    fingerprint = Column(String(64), nullable=False)
    vectors = Column(LargeBinary().with_variant(LONGBLOB, 'mysql'), nullable=False)
    chunk_count = Column(Integer, nullable=False)


class AttachmentReadCache(Base):
    __tablename__ = 'attachment_read_cache'
    attachment_id = Column(String(36), ForeignKey('chat_attachments.id', ondelete='CASCADE'), primary_key=True)
    cache_key = Column(String(64), primary_key=True)
    content = Column(Text().with_variant(LONGTEXT, 'mysql'), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
