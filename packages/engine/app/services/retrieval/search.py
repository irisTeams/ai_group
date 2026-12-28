"""文档存储适配器。按指定的知识库与文档范围查找、重排和分页。"""
from dataclasses import replace
import inspect

from app.repositories.document_store import DocStoreConnection
from app.models.chunk import FusionExpr, OrderByExpr, SearchResult
from .hybrid import HybridSearch, _rerank_window
from .utils import finite_score, result_scores, score_fields


class Dealer:
    def __init__(self, dataStore: DocStoreConnection):
        self.hybrid = HybridSearch()
        self.qryr = self.hybrid.qryr
        self.dataStore = dataStore

    async def search(
        self,
        req: dict,
        idx_names: str | list[str],
        kb_ids: list[str],
        emb_mdl=None,
        highlight: bool | list = False,
        rank_feature: dict | None = None,
    ) -> SearchResult:
        doc_ids = req.get("doc_ids")
        if not kb_ids or doc_ids == []:
            return SearchResult()
        condition = {"kb_id": kb_ids, "available_int": 1}
        if doc_ids is not None:
            condition["doc_id"] = doc_ids
        fields = [
            "docnm_kwd", "content_ltks", "kb_id",
            "title_tks", "important_kwd", "position_int", "doc_id",
            "page_num_int", "top_int", "doc_type_kwd",
            "available_int", "content_with_weight",
        ]
        limit = int(req.get("size", 8))
        offset = (int(req.get("page", 1)) - 1) * limit
        topk = int(req.get("topk", 1024))
        similarity = float(req.get("similarity", 0.2))
        vector_weight = float(req.get("vector_similarity_weight", 0.3))
        if not 0 <= vector_weight <= 1:
            raise ValueError("向量权重应在 0 到 1 之间")
        question = req.get("question", "")

        def lookup(expressions: list, order_by: OrderByExpr | None = None) -> SearchResult:
            # 降低匹配门槛时仍使用同一份范围约束，不能读入未选中的文档。
            result = self.dataStore.search(
                fields, [], condition, expressions, order_by, offset, limit, idx_names, kb_ids, rank_feature,
            )
            total = self.dataStore.get_total(result)
            ids = self.dataStore.get_doc_ids(result)
            rows = self.dataStore.get_fields(result, fields) if ids else {}
            scores = result_scores(self.dataStore, result) if ids and expressions else {}
            records = {}
            for key in ids:
                row = rows.get(key)
                if not row or not row.get("available_int", 1):
                    continue
                if "kb_id" in row and row["kb_id"] not in kb_ids:
                    continue
                if doc_ids is not None and row.get("doc_id") not in doc_ids:
                    continue
                records[key] = {**row, **score_fields(row, scores.get(key))} if scores else row
            total -= len(ids) - len(records)
            return SearchResult(total=total, ids=list(records), fields_map=records)

        if not question:
            return lookup([], OrderByExpr(fields=[
                ("chunk_order_int", 0),
                ("page_num_int", 0),
                ("top_int", 0),
                ("create_timestamp_flt", 1),
            ]))

        text, keywords = self.qryr.question(question, min_match=0.3)
        if text is None:
            return SearchResult()

        dense = await self.hybrid.get_vector(question, emb_mdl, topk, similarity) if vector_weight else None
        if dense is None:
            result = lookup([text])
        else:
            fusion = FusionExpr("weighted_sum", topk, {"weights": f"{1 - vector_weight:g},{vector_weight:g}"})
            result = lookup([text, dense, fusion])
            if not result.ids and result.total == 0:
                relaxed, _ = self.qryr.question(question, min_match=0.1)
                # 复用同一次查询的向量，避免重复请求嵌入服务。
                relaxed_dense = replace(dense, extra_options={"similarity": min(similarity, 0.17)})
                result = lookup([relaxed, relaxed_dense, fusion])

        if dense is not None:
            words = (word for term in keywords for word in self.qryr.tw.split(term) if len(word) >= 2)
            keywords = list(dict.fromkeys([*keywords, *words]))[:32]
        result.keywords = keywords
        return result

    async def retrieval(
        self,
        question: str,
        embd_mdl,
        tenant_ids: str | list[str],
        kb_ids: list[str],
        page: int = 1,
        page_size: int = 8,
        similarity_threshold: float = 0.2,
        vector_similarity_weight: float = 0.3,
        top: int = 1024,
        doc_ids: list[str] | None = None,
        aggs: bool = True,
        rerank_mdl=None,
        highlight: bool = False,
        rank_feature: dict | None = None,
    ) -> dict:
        if page < 1 or page_size < 1:
            raise ValueError("页码和每页数量必须大于零")
        window = _rerank_window(page_size, top if rerank_mdl else 0)
        window = max(page_size, window - window % page_size)
        page_index, offset = divmod((page - 1) * page_size, window)
        req = {
            "doc_ids": doc_ids,
            "page": page_index + 1,
            "size": window,
            "question": question,
            "topk": top,
            "similarity": similarity_threshold,
            "vector_similarity_weight": vector_similarity_weight,
        }
        result = await self.search(req, tenant_ids, kb_ids, embd_mdl, highlight, rank_feature)
        records = result.fields_map or {}
        chunks = []
        for chunk_id in result.ids:
            field = records[chunk_id]
            chunks.append({
                "chunk_id": chunk_id,
                "content_ltks": field.get("content_ltks", ""),
                "content_with_weight": field.get("content_with_weight", ""),
                "doc_id": field.get("doc_id", ""),
                "docnm_kwd": field.get("docnm_kwd", ""),
                "kb_id": field.get("kb_id", ""),
                "positions": field.get("position_int", []),
                "doc_type_kwd": field.get("doc_type_kwd", "text"),
                **score_fields(field),
            })

        if rerank_mdl and len(chunks) > 1:
            chunks = await self._rerank(question, chunks, rerank_mdl)
        return {
            "total": result.total,
            "chunks": chunks[offset:offset + page_size],
            "doc_aggs": self._build_aggregations(chunks) if aggs else [],
        }

    @staticmethod
    async def _rerank(question: str, chunks: list[dict], model) -> list[dict]:
        texts = [item["content_with_weight"] or item["content_ltks"] for item in chunks]
        try:
            result = model.similarity(question, texts)
            scores, _ = await result if inspect.isawaitable(result) else result
            scores = [finite_score(score) for score in scores]
            if len(scores) != len(chunks) or None in scores:
                return chunks
        except Exception:
            # 重排失败时保留原始顺序和分数，异常正文可能包含服务端返回的敏感内容。
            return chunks
        for chunk, score in zip(chunks, scores):
            chunk["similarity"] = score
        return sorted(chunks, key=lambda chunk: chunk["similarity"], reverse=True)

    def _build_aggregations(self, chunks: list[dict]) -> list[dict]:
        counts = {}
        for chunk in chunks:
            name = chunk["docnm_kwd"]
            key = chunk["doc_id"] or name
            if not key:
                continue
            if key not in counts:
                counts[key] = {"doc_name": name, "doc_id": chunk["doc_id"], "count": 0}
            counts[key]["count"] += 1
        return sorted(counts.values(), key=lambda row: row["count"], reverse=True)[:20]
