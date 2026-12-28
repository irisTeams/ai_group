"""将知识图谱命中的实体和关系整理成可引用的上下文。"""
import uuid

from app.services.discussion.context import count_uncached_tokens
from app.services.retrieval.hybrid import HybridSearch
from app.services.retrieval.utils import finite_score, result_scores, score_fields


class KGSearch:
    def __init__(self, dataStore=None):
        self.hybrid = HybridSearch()
        self.dataStore = dataStore

    async def retrieval(
        self,
        question: str,
        tenant_ids: str | list[str],
        kb_ids: list[str],
        emb_mdl=None,
        llm=None,
        max_token: int = 8196,
        ent_topn: int = 6,
        rel_topn: int = 6,
        comm_topn: int = 1,
        ent_sim_threshold: float = 0.3,
        rel_sim_threshold: float = 0.3,
    ) -> dict:
        if self.dataStore is None or not kb_ids or max_token <= 0:
            return {}
        expression, _ = self.hybrid.qryr.question(question)
        if expression is None:
            return {}

        content = "---- Knowledge Graph Context ----"
        scores: dict[str, float] = {}
        has_rows = False
        for kind, title, limit, threshold in (
            ("entity", "Entities", ent_topn, ent_sim_threshold),
            ("relation", "Relations", rel_topn, rel_sim_threshold),
        ):
            if limit <= 0:
                continue
            heading = f"\n\n--- {title} ---"
            rows = self._ranked_rows(expression, kb_ids, kind, threshold)
            for label, values, _ in rows[:limit]:
                suffix = f" (sim={values['similarity']:.3f})" if "similarity" in values else ""
                candidate = f"{content}{heading}\n- {label}{suffix}"
                if count_uncached_tokens(candidate) > max_token:
                    continue
                content = candidate
                heading = ""
                has_rows = True
                # 只汇总实际写入上下文的命中项，综合分不能代替向量相似度。
                for field, score in values.items():
                    scores[field] = max(score, scores.get(field, score))

        if not has_rows:
            return {}
        return {
            "chunk_id": str(uuid.uuid4()),
            "content_with_weight": content,
            "doc_type_kwd": "kg_context",
            "docnm_kwd": "Knowledge Graph",
            **scores,
        }

    def _ranked_rows(
        self, expression, kb_ids: list[str], kind: str, threshold: float,
    ) -> list[tuple[str, dict[str, float], float]]:
        entity = kind == "entity"
        fields = (["entity_kwd", "rank_flt"] if entity
                  else ["from_entity_kwd", "to_entity_kwd", "weight_int"])
        filters = {"kb_id": kb_ids, "knowledge_graph_kwd": kind}
        result = self.dataStore.search(fields, [], filters, [expression], None, 0, 20, [], kb_ids)
        if result is None:
            return []
        records = self.dataStore.get_fields(result, fields)
        scores = result_scores(self.dataStore, result)
        rows = {}
        for key in self.dataStore.get_doc_ids(result):
            record = records.get(key, {})
            if entity:
                label = record.get("entity_kwd")
                weight = finite_score(record.get("rank_flt"))
            else:
                left, right = record.get("from_entity_kwd"), record.get("to_entity_kwd")
                label = f"{left} -> {right}" if left and right else None
                weight = finite_score(record.get("weight_int"))
            if not label:
                continue
            values = score_fields(record, scores.get(key))
            score = values.get("similarity")
            if score is not None and score < threshold:
                continue
            # 缺少相似度时仍可使用存储端给出的图权重和原有命中顺序。
            priority = weight if weight is not None else 1.0
            if score is not None:
                priority *= score
            if label not in rows or (score is not None, priority) > ("similarity" in rows[label][1], rows[label][2]):
                rows[label] = (label, values, priority)
        return sorted(rows.values(), key=lambda row: ("similarity" in row[1], row[2]), reverse=True)
