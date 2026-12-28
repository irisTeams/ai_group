"""Turn-local, extractive history. Quotes never become persisted model memories."""
from dataclasses import dataclass
import re

from app.services.discussion.context import count_tokens
from app.services.documents.text_search import candidate_terms


# A long deployment window is not a reason to resend an entire archive for every
# reviewer. The per-call input and spending limits can reduce this much further.
MAX_HISTORY_INPUT = 32_768
MESSAGE_OVERHEAD = 16
_TERMINAL = ("chat", "aggregation")
_SENTENCE = re.compile(r"[^。！？!?；;\n\r]+[。！？!?；;]?")
_CORRECTION = re.compile(
    r"更正|修正|纠正|改为|改成|改到|调整为|现在是|之前说错|作废|取消了|以.{1,22}为准|不再|"
    r"\b(?:correction|instead|revised|superseded|changed? to|no longer)\b", re.I)
_CONSTRAINT = re.compile(
    r"不超过|不能|不允许|不得|禁止|不要|必须|务必|只接受|只能|至少|最多|上限|下限|"
    r"硬约束|底线|限额|截止|最迟|期限|决定|选定|确定用|已确认|已选择|最终选择|已敲定|"
    r"\b(?:must|never|cannot|do not|don't|only|at most|at least|limit|deadline|"
    r"mandatory|require[ds]?|decided|confirmed|chose|chosen|selected|due by)\b", re.I)
_BUDGET = re.compile(r"预算|总价|花费|费用|支出|\bbudget\b", re.I)
_PENDING = re.compile(
    r"分歧|待(?:定|核实|验证|确认)|未(?:解决|确认|核实|验证|回答|决)|不确定|存在争议|有争议|"
    r"尚需|仍需|缺少证据|风险在于|\b(?:unresolved|pending|disagree\w*|uncertain|open question)\b", re.I)
_FACT = re.compile(
    r"(?:19|20)\d\d[-/.年]\d{1,2}|\d{1,2}月\d{1,2}[日号]|[¥￥$€£]\s*\d|"
    r"\d(?:\.\d+)?\s*(?:[%％元块万亿年月日天周岁人台家]|份额|小时|分钟|GB\b|MB\b|kg\b|USD\b|days?\b|hours?\b)|"
    r"已签|已付|已购|已完成|实测|目前有|已有", re.I)
_IGNORE = {"继续", "然后", "这个", "请问", "帮我", "我们", "是否", "一下", "如何", "怎么",
           "the", "and", "what", "how", "why", "for", "this", "that", "next", "continue"}


def question_terms(question: str) -> tuple[str, ...]:
    return tuple(term for term in candidate_terms(question) if term not in _IGNORE and 1 < len(term) <= 64)


@dataclass(frozen=True, slots=True)
class Quote:
    text: str
    position: int
    anchor: int
    score: int


def highlights(text: str, user: bool, terms: tuple[str, ...]) -> tuple[Quote, ...]:
    """Keep verbatim clauses. Overlap long unpunctuated input to protect middle facts."""
    ranked = {}
    seen = set()
    for sentence in _SENTENCE.finditer(text):
        body = sentence.group()
        for offset in range(0, max(1, len(body) - 32), 160):
            start = max(0, offset - 32)
            piece = body[start:offset + 192].strip()
            if not piece or piece in seen:
                continue
            if len(seen) < 512:
                seen.add(piece)
            folded = piece.casefold()
            matches = [folded.find(term) for term in terms if term in folded]
            score = min(36, 12 * len(matches))
            anchor = min(matches, default=0)
            for pattern, weight in (
                (_CORRECTION, 165 if user else 56),
                (_CONSTRAINT, 130 if user else 42),
                (_PENDING, 99),
                (_BUDGET, 68 if user else 20),
                (_FACT, 93 if user else 48),
            ):
                match = pattern.search(piece)
                if match:
                    anchor = match.start()
                    score += weight
                    # A specific amount or date outweighs routine follow-ups
                    # about "the budget" that mention no actual decision.
                    if user and pattern in (_CONSTRAINT, _CORRECTION, _BUDGET) and _FACT.search(piece):
                        score += 78 if pattern is _BUDGET else 24
                    break
            if not score:
                continue
            quote = Quote(piece, sentence.start() + start, anchor, score)
            ranked[piece] = quote
            if len(ranked) > 8:
                del ranked[min(ranked, key=lambda key: (ranked[key].score, ranked[key].position))]
    return tuple(sorted(ranked.values(), key=lambda item: (-item.score, -item.position)))


def message_cost(item: dict, image_cost: int) -> int:
    tokens = item["_tokens"] if "_tokens" in item else count_tokens(item["content"])
    return tokens + MESSAGE_OVERHEAD + image_cost * sum(
        file.kind == "image" for file in item.get("attachments", []))


def _shorten(text: str, tokens: int, anchor: int | None = None) -> str:
    """Shorten a single quote around its matched fact, or both ends of a recent turn."""
    def render(size):
        if anchor is None:
            half = size // 2
            return text[:half] + " … " + text[-(size - half):]
        start = max(0, min(anchor - size // 3, len(text) - size))
        return ("…" if start else "") + text[start:start + size] + ("…" if start + size < len(text) else "")

    if tokens <= 0:
        return ""
    low, high = 0, min(len(text), tokens * 8)
    while low < high:
        size = (low + high + 1) // 2
        if count_tokens(render(size)) <= tokens:
            low = size
        else:
            high = size - 1
    return render(low) if low else ""


def _digest(item: dict, limit: int, quotes: tuple[Quote, ...], recent: bool) -> dict | None:
    """Factual excerpts keep their actual author, source turn, and original order."""
    role = "用户" if item.get("role") == "user" else "AI"
    heading = f"[{item.get('round', '?')}轮 {role}摘录]\n"
    raw = item.get("_body", item["content"]).strip()
    if item.get("_images_omitted") or any(file.kind == "image" for file in item.get("attachments", [])):
        heading += "[历史图片本轮未重读]\n"
        raw = raw or "[原消息仅含附件]"
    available = limit - MESSAGE_OVERHEAD - count_tokens(heading) - 2
    if available < 8 or not raw:
        return None
    if count_tokens(raw) <= available:
        body = raw
    else:
        # Keep the lead and conclusion of the latest question and answer, and
        # reserve space between them for constraints inside long paragraphs.
        room = available // 2 if recent else available
        inserts = []
        for index, quote in enumerate(quotes):
            if room < 8:
                break
            fragment = quote.text
            share = min(room, max(42, room // min(4, len(quotes) - index)))
            if count_tokens(fragment) > share:
                fragment = _shorten(fragment, share, quote.anchor)
            if not fragment:
                continue
            inserts.append((quote.position, fragment))
            room -= count_tokens(fragment) + 3
        body = "\n…\n".join(fragment for _, fragment in sorted(inserts))
        if recent:
            ends = _shorten(raw, available - count_tokens(body) - 6)
            if ends:
                first, _, last = ends.partition(" … ")
                if body:
                    body = first + "\n…\n" + body + "\n…\n" + last
                else:
                    body = ends
    content = heading + body
    tokens = count_tokens(content)
    if not body or tokens + MESSAGE_OVERHEAD > limit:
        return None
    return {**item, "content": content, "_compressed": True, "_tokens": tokens, "attachments": []}


def fit_history(history: list[dict], capacity: int, image_cost: int = 0, *,
                question: str = "") -> tuple[list[dict], int]:
    """Preserve recent dialogue plus high-value earlier evidence, within this call's actual room."""
    limit = min(MAX_HISTORY_INPUT, capacity)
    if not history or limit <= MESSAGE_OVERHEAD:
        return [], 0
    costs = [message_cost(item, image_cost) for item in history]
    if sum(costs) <= limit:
        return history, sum(costs)

    order = sorted(range(len(history)), key=lambda i: history[i].get("_priority", -i))
    latest = history[-1].get("round")
    recent = [i for i in order if history[i].get("round") == latest and
              (history[i].get("role") == "user" or history[i].get("phase") in _TERMINAL)][:2]
    if not recent:
        recent = order[:1]
    terms = None
    extracts = {}
    for i in order:
        item = history[i]
        if "_quotes" in item:
            extracts[i] = item["_quotes"]
        else:
            if terms is None:
                terms = question_terms(question)
            extracts[i] = highlights(item["content"], item.get("role") == "user", terms)

    # The same statement is often repeated at every checkpoint. Keep its most
    # recent source, without merging quotes from different roles or rounds.
    important, seen = [], set()
    for i in reversed(range(len(history))):
        item = history[i]
        peer = item.get("role") != "user" and item.get("phase") not in _TERMINAL
        requested = item.get("_requested")
        fresh = []
        for quote in extracts[i]:
            if peer and not requested and not _PENDING.search(quote.text):
                continue
            key = item.get("role"), quote.text
            if key not in seen:
                seen.add(key)
                fresh.append(quote)
        if (fresh or requested) and i not in recent:
            important.append((i, tuple(fresh)))
    important.sort(key=lambda pair: (not history[pair[0]].get("_requested"), -pair[1][0].score if pair[1] else 0))

    selected = {}
    remaining = limit

    def take(i, item):
        nonlocal remaining
        if i in selected:
            remaining += message_cost(selected[i], image_cost)
        selected[i] = item
        remaining -= message_cost(item, image_cost)

    reserve = min(limit * 2 // 5, sum(min(144, costs[i]) for i, _ in important))
    # Allocate the shorter recent message first so a long question cannot
    # displace its answer (and vice versa).
    for rank, i in enumerate(sorted(recent, key=costs.__getitem__)):
        share = (remaining - reserve) // (len(recent) - rank)
        item = history[i] if costs[i] <= share else _digest(history[i], share, extracts[i], True)
        if item:
            take(i, item)

    for i, quotes in important:
        if remaining < MESSAGE_OVERHEAD:
            break
        share = min(remaining, 160)
        item = history[i] if costs[i] <= share else _digest(history[i], share, quotes, not quotes)
        if item:
            take(i, item)

    # Restore original text with spare space. When the latest pair itself had
    # to be condensed, don't spend the last few tokens on unrelated older text.
    tight = any(i not in selected or selected[i].get("_compressed") for i in recent)
    previous = next((history[i].get("round") for i in order
                     if history[i].get("round") != latest and history[i].get("role") == "user"), None)
    for i in order:
        if tight and i not in selected and i not in recent:
            continue
        used = message_cost(selected[i], image_cost) if i in selected else 0
        if costs[i] <= remaining + used:
            take(i, history[i])
        elif (not tight and not used and remaining >= 96 and previous is not None
              and history[i].get("round") == previous
              and (history[i].get("role") == "user" or history[i].get("phase") in _TERMINAL)):
            # A reference like "and what was the alternative?" often has no
            # lexical overlap with the immediately preceding long answer.
            digest = _digest(history[i], min(256, remaining), extracts[i], True)
            if digest:
                take(i, digest)
    return [selected[i] for i in sorted(selected)], limit - remaining
