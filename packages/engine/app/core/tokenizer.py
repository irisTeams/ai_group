"""检索索引的词项编码。分段预算由独立的离线模型分词器计算。"""
from collections import Counter
from itertools import islice
import re


_HAN = re.compile(r"[\u4e00-\u9fff]")
_LATIN = re.compile(r"[a-zA-Z]+")


class RAGTokenizer:
    """索引与查询共用的词项、子词及词频规则。"""

    def __init__(self):
        self.stopwords = {
            "的", "了", "在", "是", "我", "有", "和", "就", "不", "人",
            "都", "一", "一个", "上", "也", "很", "到", "说", "要", "去",
            "你", "会", "着", "没有", "看", "好", "自己", "这", "他", "她",
            "它", "们", "那", "些", "什么", "吗", "啊", "吧", "呢", "呀",
            "哦", "嗯", "the", "a", "an", "is", "are", "was", "were",
            "be", "been", "being", "have", "has", "had", "do", "does",
            "did", "will", "would", "can", "could", "shall", "should",
            "may", "might", "in", "on", "at", "to", "for", "of", "with",
            "by", "from", "and", "or", "not", "this", "that"
        }

    def tokenize(self, text: str) -> str:
        """保留索引中的“原词__标签”格式，含汉字的词组按字符展开。"""
        tokens = []
        for word in (text or "").split():
            if _HAN.search(word):
                for char in word:
                    tag = self._pos_tag(char, is_chinese=True) if _HAN.match(char) else "w"
                    tokens.append(f"{char}__{tag}")
            else:
                tokens.append(f"{word}__{self._pos_tag(word)}")
        return " ".join(tokens)

    def fine_grained_tokenize(self, tokenized_text: str) -> str:
        """按原有顺序保留每个英文词前 5 个二、三元组，每段至多 100 项。"""
        result = []
        for match in re.finditer(r"\S+", tokenized_text or ""):
            word = match[0].rsplit("__", 1)[0]
            if _LATIN.fullmatch(word):
                grams = (word[start:start + size] for start in range(len(word) - 1)
                         for size in (2, 3) if start + size <= len(word))
                result.extend(islice(grams, 5))
            else:
                result.append(word)
            if len(result) >= 100:
                break
        return " ".join(result[:100])

    def freq(self, text: str) -> dict[str, int]:
        words = (token.rsplit("__", 1)[0] for token in self.tokenize(text).split())
        return dict(Counter(word for word in words if word.lower() not in self.stopwords).most_common(100))

    def _pos_tag(self, word: str, is_chinese: bool = False) -> str:
        """索引标签用于匹配历史词项，汉字沿用 n 标签。"""
        if is_chinese:
            return "n"
        if word.endswith(("ing", "ed", "en")):
            return "v"
        if word.endswith("ly"):
            return "a"
        if word[0].isupper() and len(word) > 1:
            return "n"
        return "w"
