"""按本地分词预算切分原文。切点始终是 Python 字符下标，保留分隔符。"""
from collections.abc import Iterable, Iterator
import math
import re

from app.services.discussion.context import count_uncached_tokens, local_encoder

MAX_TEXT_CHARS = 1_000_000
MAX_CHUNK_TOKENS = 8192
MAX_DELIMITER_CHARS = 256
MAX_CHUNKS = 10_000
MAX_OUTPUT_CHARS = 4 * MAX_TEXT_CHARS
DEFAULT_DELIMITERS = "\n!?。；！？"

# 限制每次送入编码器的长度，避免连续重复字符导致单次分词耗时过长。
_PROBE_CHARS = 8192


class ChunkLimitError(ValueError):
    """切分请求超过输入或输出限制。"""


def fit_edge(text: str, tokens: int, from_end: bool = False) -> str:
    """取预算内的前缀或后缀。先切字符再计数，避免截断多字节字符。"""
    if not text or tokens <= 0:
        return ""

    def edge(length: int) -> str:
        return text[len(text) - length:] if from_end else text[:length]

    high = min(len(text), _PROBE_CHARS)
    probe = edge(high)
    encoder = local_encoder()
    if encoder is None:
        data = probe.encode("utf-8", errors="replace")
        part = data[-tokens:] if from_end else data[:tokens]
        return edge(len(part.decode("utf-8", errors="ignore")))
    ids = encoder.encode_ordinary(probe)
    if len(ids) <= tokens:
        return probe
    # 一个汉字可能占多个 Token。仅取完整字符的长度，始终从原文切片。
    piece = ids[-tokens:] if from_end else ids[:tokens]
    candidate = edge(len(encoder.decode(piece, errors="ignore")))
    if candidate and count_uncached_tokens(candidate) <= tokens:
        return candidate
    # 上下文变化可能改变词边界，按实际片段重新查找可用长度。
    # 一个 Unicode 码点至多占四个 UTF-8 字节。
    low, high = min(high, tokens // 4), high - 1
    while low < high:
        middle = (low + high + 1) // 2
        if count_uncached_tokens(edge(middle)) <= tokens:
            low = middle
        else:
            high = middle - 1
    return edge(low)


def split_delimited(text: str, pattern: re.Pattern | None) -> Iterator[str]:
    """按匹配终点切分，保留分隔符，捕获组不产生额外片段。"""
    if pattern is None:
        yield text
        return
    start = 0
    for match in pattern.finditer(text):
        if match.end() == start:
            continue
        yield text[start:match.end()]
        start = match.end()
    if start < len(text):
        yield text[start:]


def _split_section(
    text: str, tokens: int, overlapped_percent: float, boundary: re.Pattern | None,
) -> Iterator[str]:
    start = consumed = 0
    while consumed < len(text):
        # 限制探测范围，不反复拷贝尚未处理的整个文档。
        probe = text[start:start + min(_PROBE_CHARS, tokens * 8)]
        part = fit_edge(probe, tokens)
        if start + len(part) <= consumed:
            if start < consumed:
                # 下一字符无法和重叠部分共存时，优先继续读取新内容。
                start = consumed
                continue
            raise ChunkLimitError("每段 Token 数不足以容纳单个字符，请调至 4 或以上")
        if boundary is not None and start + len(part) < len(text):
            minimum = max(consumed - start + 1, len(part) // 2)
            cut = max((match.end() for match in boundary.finditer(part, minimum - 1)), default=0)
            # 部分词在句尾重新编码后计数会变化，重新校验实际输出。
            if cut and cut < len(part) and count_uncached_tokens(part[:cut]) <= tokens:
                part = part[:cut]
        if (part.endswith("\r") and text.startswith("\n", start + len(part))
                and start + len(part) - 1 > consumed and count_uncached_tokens(part[:-1]) <= tokens):
            part = part[:-1]
        yield part
        consumed = start + len(part)
        if consumed == len(text):
            break
        # 分隔符切段或长串重复字符会使实际段长小于预算。按实际段长
        # 计算重叠量，避免上一段被完整复制、下一段只能前进一个字符。
        overlap = int(count_uncached_tokens(part) * overlapped_percent / 100) if overlapped_percent else 0
        suffix = fit_edge(part, overlap, from_end=True)
        start = max(start + 1, consumed - len(suffix))


def split_sections(
    sections: Iterable[str],
    tokens: int,
    delimiter: str = DEFAULT_DELIMITERS,
    overlapped_percent: float = 0,
    *,
    force_delimiters: bool = False,
) -> list[str]:
    """每个独立段落重新开始计算重叠，不跨标题或显式分隔符复制正文。"""
    if not 1 <= tokens <= MAX_CHUNK_TOKENS:
        raise ChunkLimitError(f"每段 Token 数应在 1 至 {MAX_CHUNK_TOKENS} 之间")
    if not math.isfinite(overlapped_percent) or not 0 <= overlapped_percent < 100:
        raise ChunkLimitError("重叠比例应在 0% 至 100% 之间，不能等于 100%")
    if len(delimiter) > MAX_DELIMITER_CHARS:
        raise ChunkLimitError("分隔符过长，请缩短后重试")

    # 反引号中的多字符分隔符按字面匹配，普通标点只用于优选句末切点。
    terms = re.findall(r'`([^`]+)`', delimiter)
    literal = re.compile("|".join(map(re.escape, terms))) if terms else None
    boundary = re.compile("[" + re.escape(delimiter) + "]") if delimiter and not terms else None
    if force_delimiters and boundary:
        literal, boundary = boundary, None
    chunks = []
    input_size = output_size = 0
    for section in sections:
        input_size += len(section)
        if input_size > MAX_TEXT_CHARS:
            raise ChunkLimitError("内容过长，请分批处理")
        for text in split_delimited(section, literal):
            for part in _split_section(text, tokens, overlapped_percent, boundary):
                output_size += len(part)
                if len(chunks) >= MAX_CHUNKS or output_size > MAX_OUTPUT_CHARS:
                    raise ChunkLimitError("分段结果过大，请调大每段 Token 数或降低重叠比例")
                chunks.append(part)
    return chunks
