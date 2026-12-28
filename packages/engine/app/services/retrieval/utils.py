"""检索词与存储后端返回的分数归一化。显示与引用仍使用原文。"""
from collections.abc import Mapping
import math
from numbers import Real
import re


# 只折叠索引约定的全角字符，不改写带圈数字等其他兼容字符。
_WIDTH = str.maketrans({0x3000: 0x20, **{code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}})
_TRADITIONAL = str.maketrans(
    "從對於與為會個時這來發體點關係歷資議實應報話當後開門問間機權條組級師歸隊驗願讓邊選過進連達遠運裏",
    "从对于与为会个时这来发体点关系历资议实应报话当后开门问间机权条组级师归队验愿让边选过进连达远运里",
)


def add_space_between_eng_zh(text: str) -> str:
    text = re.sub(r"([a-zA-Z])([\u4e00-\u9fff])", r"\1 \2", text)
    return re.sub(r"([\u4e00-\u9fff])([a-zA-Z])", r"\1 \2", text)


def strQ2B(text: str) -> str:
    return text.translate(_WIDTH)


def tradi2simp(text: str) -> str:
    """归一化检索词表中的繁体字，未收录的字保持原样。"""
    return text.translate(_TRADITIONAL)


def is_chinese(text: str) -> bool:
    return bool(text) and len(re.findall(r"[\u4e00-\u9fff]", text)) > len(text) * 0.3


def finite_score(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (Real, str)):
        return None
    try:
        score = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return score if math.isfinite(score) else None


def result_scores(store, result) -> Mapping:
    """部分存储后端仅返回顺序，分数缺失不能视作零分。"""
    reader = getattr(store, "get_scores", None)
    if not callable(reader):
        return {}
    try:
        scores = reader(result)
    except NotImplementedError:
        return {}
    return scores if isinstance(scores, Mapping) else {}


def score_fields(record: dict, score: object = None) -> dict[str, float]:
    values = {}
    for field in ("similarity", "term_similarity", "vector_similarity"):
        number = finite_score(record.get(field))
        if number is not None:
            values[field] = number
    if "similarity" not in values and (number := finite_score(score)) is not None:
        values["similarity"] = number
    return values
