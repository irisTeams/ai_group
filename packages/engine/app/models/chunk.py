"""检索表达式、索引返回结果和分段参数。"""
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class SearchResult:
    """检索结果"""
    total: int = 0
    ids: list[str] = field(default_factory=list)
    query_vector: Optional[list[float]] = None
    fields_map: Optional[dict[str, dict]] = None       # {chunk_id: {field_name: value}}
    highlight: Optional[dict[str, str]] = None          # {chunk_id: highlighted_text}
    aggregation: Optional[list | dict] = None           # 聚合统计
    keywords: list[str] = field(default_factory=list)


# --- 检索表达式 ---

@dataclass
class MatchTextExpr:
    fields: list[str]
    matching_text: str
    topn: int = 100
    extra_options: Optional[dict] = None


@dataclass
class MatchDenseExpr:
    vector_column_name: str
    embedding_data: list[float]
    embedding_data_type: str = "float"
    distance_type: str = "cosine"
    topn: int = 100
    extra_options: Optional[dict] = None


@dataclass
class MatchSparseExpr:
    vector_column_name: str
    embedding_data: list[float]
    topn: int = 100
    extra_options: Optional[dict] = None


@dataclass
class MatchTensorExpr:
    vector_column_name: str
    embedding_data: list[float]
    topn: int = 100
    extra_options: Optional[dict] = None


@dataclass
class FusionExpr:
    method: str = "weighted_sum"       # "weighted_sum" | "rrf"
    topn: int = 100
    fusion_params: Optional[dict] = None


@dataclass
class OrderByExpr:
    fields: list[tuple[str, int]] = field(default_factory=list)  # [(field, 0|1)]


MatchExpr = MatchTextExpr | MatchDenseExpr | MatchSparseExpr | MatchTensorExpr | FusionExpr


@dataclass
class TokenChunkerConfig:
    """TokenChunker 配置"""
    delimiter_mode: str = "token_size"          # "token_size" | "delimiter" | "one"
    chunk_token_size: int = 512
    delimiters: list[str] = field(default_factory=lambda: ["\n"])
    overlapped_percent: float = 0.0
    children_delimiters: list[str] = field(default_factory=list)
    table_context_size: int = 0
    image_context_size: int = 0
