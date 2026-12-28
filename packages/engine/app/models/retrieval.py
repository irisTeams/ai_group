"""
检索相关的 Pydantic 模型
"""
from pydantic import BaseModel, Field
from typing import Optional


class SearchRequest(BaseModel):
    kb_ids: list[str] = Field(min_length=1, max_length=30)
    project_id: Optional[str] = None
    question: str = Field(min_length=1, max_length=4000)
    page: int = Field(default=1, ge=1, le=100)
    page_size: int = Field(default=8, ge=1, le=50)
    similarity_threshold: float = Field(default=0.2, ge=0, le=1)
    vector_similarity_weight: float = Field(default=0.3, ge=0, le=1)
    top_k: int = Field(default=1024, ge=1, le=5000)
    doc_ids: Optional[list[str]] = None
    highlight: bool = False


class SearchResponse(BaseModel):
    total: int = 0
    chunks: list[dict] = []
    doc_aggs: list[dict] = []
    keywords: list[str] = []
    method: str = "keyword"
    warnings: list[str] = []
    candidate_limit: int = 5000
    truncated: bool = False
    rerank: dict = Field(default_factory=lambda: {"status": "disabled", "model": None, "candidates": 0})


class ChunkResponse(BaseModel):
    chunk_id: str
    content_with_weight: str
    content_ltks: str = ""
    doc_id: str = ""
    docnm_kwd: str = ""
    kb_id: str = ""
    similarity: float = 0.0
    vector_similarity: float = 0.0
    term_similarity: float = 0.0
    positions: list[int] = []
    doc_type_kwd: str = "text"
    highlight: Optional[str] = None
