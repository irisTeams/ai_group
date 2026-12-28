"""为已检索的片段组织文档上下文与句子引用。"""
from collections import defaultdict
import json
import re

from app.services.chunking.utils import num_tokens_from_string


def _content(item: dict) -> str:
    return item.get("content_with_weight") or item.get("content_ltks", "")


def _source_line(value: str) -> str:
    """文档名和摘录各占一行，正文不能伪造新的来源标题或上下文结束标签。"""
    line = json.dumps(value, ensure_ascii=False)[1:-1]
    if line.lstrip().startswith("#"):
        line = line.replace("#", r"\u0023", 1)
    line = line.replace("<", r"\u003c").replace(">", r"\u003e")
    return line.replace("\u2028", r"\u2028").replace("\u2029", r"\u2029")


def kb_prompt(
    kbinfos: dict,
    max_tokens: int = 4096,
    quote: bool = True,
) -> list[str]:
    """每篇文档输出一个小节，标题、段落编号与换行均占用预算。"""
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for chunk in kbinfos.get("chunks", []):
        name = chunk.get("docnm_kwd") or "未命名文档"
        groups[(chunk.get("doc_id", ""), name)].append(chunk)

    prompts = []
    remaining = max_tokens
    for (_, name), chunks in groups.items():
        if remaining <= 0:
            break
        section = f"## {_source_line(name)}"
        separator = num_tokens_from_string("\n") if prompts else 0
        used = 0
        for index, chunk in enumerate(chunks, 1):
            content = _content(chunk)
            if not content:
                continue
            line = _source_line(content)
            entry = f"### {index}. {line}" if quote else line
            candidate = f"{section}\n{entry}"
            size = num_tokens_from_string(candidate) + separator
            if size > remaining:
                continue
            section = candidate
            used = size
        if used:
            remaining -= used
            prompts.append(section)
    return prompts


def insert_citations(
    answer: str,
    chunks: list[dict],
) -> tuple[str, set[int]]:
    """按句子词项重合度标记候选来源。返回的索引仅包含正文中标出的片段。"""
    if not answer or not chunks:
        return answer, set()

    def terms(text: str) -> set[str]:
        return set(re.findall(r"\w+", text.lower()))

    chunk_terms = [terms(_content(chunk)) for chunk in chunks]
    cited = set()
    result = []
    for sentence in _split_sentences_preserve_code(answer):
        result.append(sentence)
        if len(sentence.strip()) < 5 or sentence.startswith("```"):
            continue
        words = terms(sentence)
        if not words:
            continue
        matches = []
        for index, source in enumerate(chunk_terms):
            if len(words & source) > len(words) / 2:
                matches.append(index)
                if len(matches) == 3:
                    break
        if matches:
            result.append("[ID:" + ",".join(map(str, matches)) + "]")
            cited.update(matches)
    return "".join(result), cited


def _split_sentences_preserve_code(text: str) -> list[str]:
    """代码块独立保留，不把引用写入可执行代码。"""
    result = []
    start = 0
    for block in re.finditer(r"```[\s\S]*?```", text):
        result.extend(re.split(r"(?<=[。！？\n])", text[start:block.start()]))
        result.append(block[0])
        start = block.end()
    result.extend(re.split(r"(?<=[。！？\n])", text[start:]))
    return result
