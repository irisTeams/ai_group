"""按父段聚合检索结果。"""
from collections import defaultdict

from app.services.retrieval.utils import finite_score


def retrieval_by_children(chunks: list[dict]) -> list[dict]:
    """按原始次序连接同一父段的子段，平均值只使用已报告的分数。"""
    groups: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    merged = []
    for chunk in chunks:
        parent = chunk.get("mom_id")
        if parent:
            groups[(chunk.get("kb_id", ""), chunk.get("doc_id", ""), parent)].append(chunk)
        else:
            merged.append(chunk)
    if not groups:
        return chunks

    for (_, _, parent), children in groups.items():
        combined = {
            **children[0],
            "chunk_id": parent,
            "content_with_weight": "\n".join(
                item.get("content_with_weight") or item.get("content_ltks", "") for item in children
            ),
            "is_merged": True,
        }
        for field in ("similarity", "term_similarity", "vector_similarity"):
            values = [score for item in children if (score := finite_score(item.get(field))) is not None]
            if values:
                combined[field] = sum(values) / len(values)
            else:
                combined.pop(field, None)
        merged.append(combined)

    def ranking(item: dict) -> tuple[bool, float]:
        score = finite_score(item.get("similarity"))
        return score is not None, score or 0.0

    return sorted(merged, key=ranking, reverse=True)
