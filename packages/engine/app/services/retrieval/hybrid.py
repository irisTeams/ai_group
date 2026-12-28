"""将关键词重合度与向量余弦相似度合并。"""
import inspect
import math

import numpy as np

from app.models.chunk import MatchDenseExpr
from .queryer import FulltextQueryer


class HybridSearch:
    def __init__(self):
        self.qryr = FulltextQueryer()

    def hybrid_similarity(
        self,
        avec: list[float],
        bvecs: list[list[float]],
        atks: list[str],
        btkss: list[list[str]],
        tkweight: float = 0.3,
        vtweight: float = 0.7,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """按顺序返回融合得分、关键词得分和向量得分。"""
        query = np.asarray(avec, dtype=np.float32)
        candidates = np.asarray(bvecs, dtype=np.float32)
        terms = self.token_similarity(atks, btkss)
        if not len(candidates):
            return terms, terms, np.zeros_like(terms)
        norms = np.linalg.norm(candidates, axis=1) * np.linalg.norm(query)
        valid = norms > 0
        vectors = np.divide(candidates @ query, norms, out=np.zeros_like(norms), where=valid)
        # 缺向量的片段只用关键词得分。有效的正交向量则有真实的零相似度。
        scores = np.where(valid, vectors * vtweight + terms * tkweight, terms)
        return scores, terms, vectors

    def token_similarity(self, atks: list[str], btkss: list[list[str]]) -> np.ndarray:
        return np.asarray(self.qryr.token_similarity(atks, btkss))

    async def get_vector(
        self,
        txt: str,
        emb_mdl=None,
        topk: int = 10,
        similarity: float = 0.1,
    ) -> MatchDenseExpr | None:
        if emb_mdl is None:
            return None
        try:
            from app.services.embedding.embedding_service import validate_vectors
            vector = emb_mdl.encode_queries(txt)
            if inspect.isawaitable(vector):
                vector = await vector
            vector = validate_vectors([vector], 1, len(vector))[0]
        except Exception:
            # 缺失、损坏或全零向量均回退到关键词检索。
            return None

        return MatchDenseExpr(
            vector_column_name=f"q_{len(vector)}_vec",
            embedding_data=vector,
            embedding_data_type="float",
            distance_type="cosine",
            topn=topk,
            extra_options={"similarity": similarity},
        )


def _rerank_window(page_size: int, top: int = 0) -> int:
    if page_size <= 1:
        return min(30, top) if top > 0 else 30
    window = math.ceil(64 / page_size) * page_size
    return min(window, top) if top > 0 else window
