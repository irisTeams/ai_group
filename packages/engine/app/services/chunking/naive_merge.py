"""合并相邻正文，按本地分词预算切分。"""
from .splitter import split_sections


def naive_merge(
    sections: str | list[str] | list[tuple[str, str]],
    chunk_token_num: int = 128,
    delimiter: str = "\n。；！？",
    overlapped_percent: float = 0.0,
) -> list[str]:
    """先合并连续正文，再按预算切分。带位置标记的片段保留其标记。"""
    if isinstance(sections, str):
        content = sections
    else:
        parts = []
        for section in sections:
            if isinstance(section, str):
                parts.append(section)
            else:
                text, position = section
                parts.append(text)
                if position and position not in text:
                    parts.append(position)
        content = "".join(parts)
    return split_sections([content], chunk_token_num, delimiter, overlapped_percent)
