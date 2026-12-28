"""媒体上下文与分段长度工具。"""
import re

from app.services.discussion.context import count_uncached_tokens
from .splitter import fit_edge


def num_tokens_from_string(text: str) -> int:
    """与知识库入库使用相同的离线计数方式，避免缓存用户正文。"""
    return count_uncached_tokens(text)


def _take_sentences(text: str, need_tokens: int, from_end: bool = False) -> str:
    """只在可行时保留完整句子。单句过长时仍遵守上下文预算。"""
    part = fit_edge(text, need_tokens, from_end)
    if not part or len(part) == len(text):
        return part
    if from_end:
        boundary = re.search(r"[。！？\n](?=.)", part)
        excerpt = part[boundary.end():] if boundary else part
    else:
        cut = max(part.rfind(mark) for mark in "。！？\n")
        excerpt = part[:cut + 1] if cut >= 0 else part
    return excerpt if num_tokens_from_string(excerpt) <= need_tokens else part
