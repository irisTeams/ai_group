"""Recognise the reserved evidence notation without rewriting other Markdown."""
import re
from collections.abc import Callable, Iterator
from itertools import chain


_LABEL = re.compile(r"\[\s*(?:\[\s*)?(?:\*\*|__)?([WDMH][a-f0-9]{12}|来源[ \t]*(?:\d+|未核实))"
                    r"(?:\*\*|__)?(?:\s*\])?\s*\]")
_FENCE = re.compile(r"^(?:[ \t]*>)*[ \t]*(`{3,}|~{3,})(.*)$")
_TOKEN = re.compile(r"\\.|`+|\[|\]")
_SPACE = re.compile(r"[ \t]*(?:\r?\n[ \t]*)?")
_URL = re.compile(r"(?:[a-z][\w+.-]*:|/|\.{1,2}/|<|#)", re.I)
_REFERENCE = re.compile(r"^[ \t]{0,3}\[([^\]\n]+)\]:[ \t]*\S", re.M)


def markdown_lines(content: str) -> Iterator[tuple[str, bool]]:
    """Quoted peer output can contain code examples at any quote depth."""
    fence = ""
    allow_indented_code = True
    for line in content.splitlines(keepends=True):
        if not fence and allow_indented_code and line.startswith(("    ", "\t")):
            yield line, False
            continue
        match = _FENCE.match(line.rstrip("\r\n"))
        if match:
            if not fence:
                fence = match[1]
            elif match[1].startswith(fence) and not match[2].strip():
                fence = ""
        allow_indented_code = bool(match) or not line.strip()
        yield line, not (match or fence)


def _brackets(text: str) -> dict[int, int]:
    # Pair backtick runs of equal length before parsing square brackets.
    # A stray backtick must not hide all the citations that follow it.
    tokens = list(_TOKEN.finditer(text))
    ticks, closing = {}, {}
    for token in reversed(tokens):
        if token[0].startswith("`"):
            closing[token.start()] = ticks.get(token[0], 0)
            ticks[token[0]] = token.end()
    pairs, stack, skip = {}, [], 0
    for token in tokens:
        if token.start() < skip:
            continue
        if token[0] == "[":
            stack.append(token.start())
            pairs[token.start()] = 0
        elif token[0] == "]" and stack:
            pairs[stack.pop()] = token.end()
        else:
            skip = closing.get(token.start(), 0)
    return pairs


def _destination(text: str, end: int, closing: dict[int, int]) -> int:
    """Consume the entire destination, including nested parentheses and title."""
    pos = _SPACE.match(text, end).end()
    if not text.startswith("(", pos):
        return end
    if pos in closing:
        return closing[pos] or end
    start = _SPACE.match(text, pos + 1).end()
    if pos != end and not _URL.match(text, start):
        return end  # An ordinary parenthetical remark after a citation.
    # Cache nested pairs and unmatched openers. Even a truncated answer
    # with thousands of repeated "[id](" fragments needs only one scan.
    stack, quote, escaped = [pos], "", False
    closing[pos] = 0
    for index in range(start, len(text)):
        char = text[index]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif quote:
            if char == quote:
                quote = ""
        elif index == start and char == "<":
            quote = ">"
        elif char in ("'", '"') and text[index - 1].isspace():
            quote = char
        elif char == "(":
            stack.append(index)
            closing[index] = 0
        elif char == ")":
            closing[stack.pop()] = index + 1
            if not stack:
                return index + 1
    return end


def _paragraph_citations(text: str, references: set[str]) -> Iterator[tuple[int, int, str]]:
    if "[" not in text:
        return
    pairs = _brackets(text)
    closing = {}
    skip = 0
    for start, end in pairs.items():
        if start < skip or not end:
            continue
        tail = _destination(text, end, closing)
        label = _LABEL.fullmatch(text, start, end)
        if not label:
            if tail != end:
                skip = tail  # Ordinary links, including code and brackets in the title.
            continue
        if tail == end and text.startswith(":", end) and not text[text.rfind("\n", 0, start) + 1:start].strip():
            # A reference definition could hijack a later generated [来源 N].
            tail = text.find("\n", end)
            tail = len(text) if tail < 0 else tail
        elif alias_end := pairs.get(end):
            alias = text[end + 1:alias_end - 1]
            if alias.casefold() in references and not _LABEL.fullmatch(text, end, alias_end):
                tail = alias_end
        if start > skip and text[start - 1] == "!":
            start -= 1  # Never turn an evidence link into a remote image.
        yield start, tail, label[1]
        skip = tail


def citation_spans(content: str) -> Iterator[tuple[int, int, str]]:
    if "[" not in content:
        return
    references = {name.casefold() for name in _REFERENCE.findall(content)}
    start = end = 0
    for line, prose in chain(markdown_lines(content), [("", False)]):
        if not prose or not line.strip():
            for left, right, key in _paragraph_citations(content[start:end], references):
                yield start + left, start + right, key
            start = end + len(line)
        end += len(line)


def rewrite_citations(content: str, replace: Callable[[str], str]) -> str:
    """Only the run's evidence table may supply a destination for a citation."""
    parts, copied = [], 0
    for start, end, key in citation_spans(content):
        parts.extend((content[copied:start], replace(key)))
        copied = end
    return "".join((*parts, content[copied:]))
