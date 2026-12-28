"""
SQLAlchemy ORM 模型

映射 ai_group 数据库的所有表。
"""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Column, String, Text, Integer, Float, Boolean, DateTime,
    ForeignKey, JSON, BLOB, Index, UniqueConstraint, text,
)
from sqlalchemy.orm import relationship

from app.core.database import Base
from app.core.workspace_keys import ApiKey


def gen_uuid() -> str:
    return str(uuid.uuid4())


# ---------- 模型服务商 ----------
class ModelProvider(Base):
    __tablename__ = "model_providers"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    name = Column(String(100), nullable=False)
    icon = Column(String(10), nullable=False, default="model")
    color = Column(String(7), nullable=False, default="#10A37F")
    api_base = Column(String(512), nullable=False, default="")
    description = Column(String(500), nullable=False, default="")
    sort_order = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    models = relationship("ModelConfig", back_populates="provider", cascade="all, delete-orphan")


# ---------- 模型配置 ----------
class ModelConfig(Base):
    __tablename__ = "model_configs"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    name = Column(String(100), nullable=False)
    icon = Column(String(10), nullable=False, default="model")
    color = Column(String(7), nullable=False, default="#10A37F")
    description = Column(String(500), nullable=False, default="")
    provider_id = Column(String(36), ForeignKey("model_providers.id", ondelete="CASCADE"), nullable=False)
    model_name = Column(String(200), nullable=False, default="")
    api_base = Column(String(512), nullable=False, default="")
    api_key = Column(ApiKey(), nullable=False, default="")
    is_chief_judge = Column(Boolean, nullable=False, default=False)
    enabled = Column(Boolean, nullable=False, default=True)
    context_window = Column(Integer, nullable=False, default=131072)
    sort_order = Column(Integer, nullable=False, default=0)
    # 模型模态：text 文本对话 / video 视频生成 / image 图片生成
    modality = Column(String(16), nullable=False, default="text")
    # 是否支持图片输入（用于决定是否显示文件上传入口）
    accepts_image = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    provider = relationship("ModelProvider", back_populates="models")


# ---------- 知识库 ----------
class KnowledgeBase(Base):
    __tablename__ = "knowledge_bases"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    file_type = Column(String(20), nullable=False, default="pdf")
    file_size = Column(String(50), nullable=False, default="0 KB")
    status = Column(String(20), nullable=False, default="已创建")
    enabled = Column(Boolean, nullable=False, default=True)
    doc_count = Column(Integer, nullable=False, default=0)
    chunk_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    documents = relationship("Document", back_populates="knowledge_base", cascade="all, delete-orphan")


# ---------- 文档 ----------
class Document(Base):
    __tablename__ = "documents"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    kb_id = Column(String(36), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False)
    filename = Column(String(500), nullable=False)
    file_type = Column(String(20), nullable=False, default="")
    file_size = Column(Integer, nullable=False, default=0)
    status = Column(String(20), nullable=False, default="待处理")
    chunk_count = Column(Integer, nullable=False, default=0)
    error_msg = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    knowledge_base = relationship("KnowledgeBase", back_populates="documents")
    chunks = relationship("Chunk", back_populates="document", cascade="all, delete-orphan")


# ---------- 知识块 ----------
class Chunk(Base):
    __tablename__ = "chunks"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    doc_id = Column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    kb_id = Column(String(36), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False)
    content_with_weight = Column(Text, nullable=False)
    content_ltks = Column(Text, nullable=True)
    content_sm_ltks = Column(Text, nullable=True)
    title_tks = Column(Text, nullable=True)
    title_sm_tks = Column(Text, nullable=True)
    important_kwd = Column(Text, nullable=True, comment="JSON 关键词列表")
    doc_type_kwd = Column(String(20), nullable=False, default="text")
    position_info = Column(JSON, nullable=True)
    mom_id = Column(String(36), nullable=True)
    available_int = Column(Boolean, nullable=False, default=True)
    vector_768 = Column(BLOB, nullable=True, comment="嵌入向量")
    token_count = Column(Integer, nullable=False, default=0)
    chunk_order = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    document = relationship("Document", back_populates="chunks")

    __table_args__ = (
        Index("idx_chunk_doc", "doc_id"),
        Index("idx_chunk_kb", "kb_id"),
        Index("idx_chunk_available", "available_int"),
        Index("idx_chunk_mom", "mom_id"),
    )


# ---------- 会话 ----------
class Session(Base):
    __tablename__ = "sessions"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    title = Column(String(300), nullable=False, default="新讨论")
    preview = Column(String(500), nullable=False, default="")
    phase = Column(String(20), nullable=False, default="idle")
    model_ids = Column(JSON, nullable=True, comment="参与模型 ID 列表")
    chief_judge_id = Column(String(36), nullable=True)
    message_count = Column(Integer, nullable=False, default=0)
    is_discussing = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    messages = relationship("SessionMessage", back_populates="session", cascade="all, delete-orphan",
                            order_by="SessionMessage.created_at")


# ---------- 会话消息 ----------
class SessionMessage(Base):
    __tablename__ = "session_messages"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    session_id = Column(String(36), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False)
    type = Column(String(10), nullable=False, default="user")
    model_id = Column(String(36), nullable=True)
    content = Column(Text, nullable=False)
    phase = Column(String(20), nullable=False, default="idle")
    reply_to = Column(String(36), nullable=True)
    round = Column(Integer, nullable=False, default=1, comment="讨论轮次编号")
    images = Column(JSON, nullable=True, comment="用户消息中上传的图片URL列表")
    metadata_ = Column("metadata", JSON, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    session = relationship("Session", back_populates="messages")


# ---------- 会话-模型关联 ----------
class SessionModelLink(Base):
    __tablename__ = "session_model_links"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    session_id = Column(String(36), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False)
    model_id = Column(String(36), ForeignKey("model_configs.id", ondelete="CASCADE"), nullable=False)
    role = Column(String(20), nullable=False, default="discussant")
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    __table_args__ = (
        UniqueConstraint("session_id", "model_id", name="uk_session_model"),
    )


# ---------- Embedding 模型配置 ----------
class EmbeddingConfig(Base):
    __tablename__ = "embedding_configs"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    name = Column(String(100), nullable=False)
    icon = Column(String(10), nullable=False, default="database")
    color = Column(String(7), nullable=False, default="#6C5CE7")
    description = Column(String(500), nullable=False, default="")
    provider = Column(String(50), nullable=False, default="openai")
    model_name = Column(String(200), nullable=False, default="text-embedding-3-small")
    api_base = Column(String(512), nullable=False, default="")
    api_key = Column(ApiKey(), nullable=False, default="")
    dimension = Column(Integer, nullable=False, default=1536)
    enabled = Column(Boolean, nullable=False, default=True)
    is_default = Column(Boolean, nullable=False, default=False)
    sort_order = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


# ---------- Rerank 模型配置 ----------
class RerankConfig(Base):
    __tablename__ = "rerank_configs"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    name = Column(String(100), nullable=False)
    icon = Column(String(10), nullable=False, default="rank")
    color = Column(String(7), nullable=False, default="#0984E3")
    description = Column(String(500), nullable=False, default="")
    provider = Column(String(50), nullable=False, default="bm25")
    model_name = Column(String(200), nullable=False, default="")
    api_base = Column(String(512), nullable=False, default="")
    api_key = Column(ApiKey(), nullable=False, default="")
    enabled = Column(Boolean, nullable=False, default=True)
    is_default = Column(Boolean, nullable=False, default=False)
    sort_order = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)
