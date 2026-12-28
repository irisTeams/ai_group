"""Search index access used by retrieval adapters."""
from abc import ABC, abstractmethod
from typing import Any

from app.models.chunk import MatchExpr, OrderByExpr


class DocStoreConnection(ABC):
    """索引读取契约。可选的 get_scores 仅在存储返回真实评分时提供。"""

    @abstractmethod
    def search(
        self,
        select_fields: list[str],
        highlight_fields: list[str],
        condition: dict,
        match_exprs: list[MatchExpr],
        order_by: OrderByExpr | None,
        offset: int,
        limit: int,
        index_names: str | list[str],
        knowledgebase_ids: list[str],
        rank_feature: dict | None = None,
    ) -> Any:
        ...

    @abstractmethod
    def get_total(self, search_result: Any) -> int:
        ...

    @abstractmethod
    def get_doc_ids(self, search_result: Any) -> list[str]:
        ...

    @abstractmethod
    def get_fields(self, search_result: Any, fields: list[str]) -> dict[str, dict]:
        ...
