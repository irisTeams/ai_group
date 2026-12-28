"""按标题边界切分。保留前言和换行，不向每个子节重复复制父节正文。"""
from collections import Counter
from collections.abc import Iterable, Iterator
from io import StringIO
import re

from app.models.chunk import TokenChunkerConfig
from .splitter import DEFAULT_DELIMITERS, split_sections

BODY_LEVEL = 9999
_MARKDOWN_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+|$)")
_CHAPTER = re.compile(r"^\s*第[零〇一二三四五六七八九十百千两\d]+([章节篇部])")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)")


def _levels(lines: Iterable[str]) -> Iterator[int]:
    fence = ""
    for line in lines:
        marker = _FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            yield BODY_LEVEL
            continue
        if marker:
            fence = marker[1]
            yield BODY_LEVEL
            continue
        heading = _MARKDOWN_HEADING.match(line)
        chapter = _CHAPTER.match(line)
        if heading:
            yield len(heading[1])
        elif chapter:
            yield 2 if chapter[1] == "节" else 1
        elif line.startswith("【") and line.find("】", 2) >= 2:
            yield 2
        else:
            yield BODY_LEVEL


def resolve_title_levels(line_records: list[dict]) -> dict:
    levels = list(_levels(record.get("text", "") for record in line_records))
    counts = Counter(level for level in levels if level != BODY_LEVEL)
    return {
        "levels": levels,
        "most_level": max(counts, key=counts.get, default=1),
        "source": "frequency",
    }


def _sections(text: str, depth: int) -> Iterator[str]:
    # StringIO 保留 CRLF，不为大量空行创建行字典。索引直接映射回原文。
    start = offset = 0
    with StringIO(text, newline="") as lines:
        for level in _levels(lines):
            if level <= depth and offset > start:
                yield text[start:offset]
                start = offset
            offset = lines.tell()
    if start < len(text):
        yield text[start:]


class TitleChunker:
    def __init__(self, config: TokenChunkerConfig | None = None):
        self.config = config or TokenChunkerConfig()

    def chunk_text(
        self, text: str, hierarchy: int = 2, delimiter: str = DEFAULT_DELIMITERS,
    ) -> list[str]:
        return split_sections(
            _sections(text, hierarchy), self.config.chunk_token_size,
            delimiter, self.config.overlapped_percent,
        )

    def chunk(
        self, line_records: list[dict], strategy: str = "hierarchy", hierarchy: int = 2,
    ) -> list[str]:
        """结构化输入可选择按标题层级切分，或按指定层级分组并隔离图表。"""
        if strategy == "hierarchy":
            return self.chunk_text("\n".join(record.get("text", "") for record in line_records), hierarchy)

        info = resolve_title_levels(line_records)
        levels = sorted(set(info["levels"]) - {BODY_LEVEL})
        target = levels[hierarchy - 1] if 0 < hierarchy <= len(levels) else info["most_level"]
        return split_sections(
            self._groups(line_records, info["levels"], target),
            self.config.chunk_token_size,
            overlapped_percent=self.config.overlapped_percent,
        )

    @staticmethod
    def _groups(records: list[dict], levels: list[int], target: int) -> Iterator[str]:
        group = []
        for record, level in zip(records, levels):
            text = record.get("text", "")
            media = record.get("type", "text") != "text"
            if group and (media or level <= target):
                yield "\n".join(group)
                group = []
            if media:
                yield text
            else:
                group.append(text)
        if group:
            yield "\n".join(group)
