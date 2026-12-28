"""将索引词项转换为全文查询表达式与检索关键词。"""
from collections import Counter
import math
import re

from app.core.tokenizer import RAGTokenizer
from app.models.chunk import MatchTextExpr
from .utils import add_space_between_eng_zh, is_chinese, strQ2B, tradi2simp

tokenizer = RAGTokenizer()


class TermWeightDealer:
    def weights(self, tokens: list[str]) -> list[tuple[str, float]]:
        """低频词的区分度较高，字母词额外加权，纯数字降权。"""
        freq = Counter(tokens)
        result = []
        for term in tokens:
            weight = math.log(len(tokens) / freq[term] + 1) + 1
            if re.fullmatch(r"[a-zA-Z]+", term):
                weight *= 1.2
            elif re.fullmatch(r"\d+", term):
                weight *= 0.8
            result.append((term, round(weight, 4)))
        return result

    def split(self, text: str) -> list[str]:
        terms = tokenizer.tokenize(text).split(maxsplit=256)[:256]
        return [word for term in terms if (word := term.rsplit("__", 1)[0])]


class SynonymDealer:
    def __init__(self):
        self.synonyms: dict[str, list[str]] = {
            "ai": ["人工智能", "artificial intelligence"],
            "rag": ["检索增强生成", "RAG"],
            "llm": ["大语言模型", "大模型"],
        }

    def lookup(self, token: str) -> list[str]:
        return self.synonyms.get(token.lower(), [])


class FulltextQueryer:
    def __init__(self):
        self.tw = TermWeightDealer()
        self.syn = SynonymDealer()
        self.query_fields = [
            "title_tks^10",
            "title_sm_tks^5",
            "important_kwd^30",
            "important_tks^20",
            "question_tks^20",
            "content_ltks^2",
            "content_sm_ltks",
        ]

    def question(
        self, txt: str, tbl: str = "qa", min_match: float = 0.6,
    ) -> tuple[MatchTextExpr | None, list[str]]:
        if not txt or not txt.strip():
            return None, []
        txt = add_space_between_eng_zh(tradi2simp(strQ2B(txt.lower())))
        txt = re.sub(r"[^\w\s\u4e00-\u9fff]", " ", txt)
        words = self.tw.split(txt)
        if not words:
            return None, []
        if is_chinese(txt):
            clauses, keywords = self._chinese_clauses(words)
        else:
            clauses, keywords = self._english_clauses(words)
        expression = MatchTextExpr(
            fields=self.query_fields,
            matching_text=" OR ".join(clauses) or txt,
            topn=100,
            extra_options={"minimum_should_match": str(min_match), "original_query": txt},
        )
        return expression, list(dict.fromkeys(keywords))[:32]

    def _english_clauses(self, words: list[str]) -> tuple[list[str], list[str]]:
        weights = self.tw.weights(words)
        keywords = []
        clauses = []
        for term, weight in weights[:32]:
            synonyms = self.syn.lookup(term)
            parts = [f"{term}^{weight}"]
            for synonym in synonyms:
                cleaned = re.sub(r"[^\w\u4e00-\u9fff]", "", synonym)
                if cleaned:
                    parts.append(f"{cleaned}^{weight / 4}")
            clauses.append("(" + " ".join(parts) + ")")
            keywords.extend([term, *synonyms])

        # 相邻词组比单词获得更高权重，优先召回保留原词序的段落。
        for (left, first), (right, second) in zip(weights, weights[1:]):
            clauses.append(f"({left} {right})^{max(first, second) * 2}")
        return clauses, keywords

    def _chinese_clauses(self, words: list[str]) -> tuple[list[str], list[str]]:
        clauses = []
        for word in words:
            weight = self.tw.weights([word])[0][1]
            parts = [f"{word}^{weight}"]
            synonyms = self.syn.lookup(word)
            if synonyms:
                quoted = " ".join(f'"{term}"' for term in synonyms)
                parts.append(f"({quoted})^0.7")
            clauses.append(f"(({' OR '.join(parts)})^5)")
        return clauses, words

    def token_similarity(self, atks: list[str], btkss: list[list[str]]) -> list[float]:
        """以查询词和相邻词对的权重计算每段文字的重合度。"""
        if not atks or not btkss:
            return [0.0] * len(btkss)
        weights = dict(self.tw.weights(atks))
        for left, right in zip(atks, atks[1:]):
            weights[f"{left}_{right}"] = max(weights[left], weights[right]) * 0.6

        total = sum(weights.values())
        similarities = []
        for words in btkss:
            counts = Counter(words)
            overlap = sum(min(weights.get(term, 0), count * 0.4) for term, count in counts.items())
            similarities.append(overlap / (total + len(words) * 0.4 + 1e-8))
        return similarities
