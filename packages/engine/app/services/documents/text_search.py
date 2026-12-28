"""Deterministic BM25 with CJK bigrams for bounded local corpora."""
import math
import re
from collections import Counter


_WORD = re.compile(r"[a-z0-9_]{2,}")
_CJK = re.compile(r"[\u4e00-\u9fff]+")
_QUERY_SPAN = re.compile(f"{_WORD.pattern}|{_CJK.pattern}")


def terms(text: str) -> list[str]:
    text = text.casefold()
    words = _WORD.findall(text)
    for span in _CJK.findall(text):
        words.extend(span[index:index + 2] for index in range(max(1, len(span) - 1)))
    return words


def candidate_terms(text: str) -> list[str]:
    """Bound SQL LIKE terms but keep the actual question after a long preamble."""
    words = {}
    for match in _QUERY_SPAN.finditer(text.casefold()):
        span = match.group()
        if span.isascii():
            # A pasted data URI or a blob of source must not become a huge LIKE pattern.
            if len(span) <= 256:
                words[span] = None
        else:
            for i in range(max(1, len(span) - 1)):
                words[span[i:i + 2]] = None
    tokens = list(words)
    if len(tokens) <= 24:
        return tokens
    # Cover the middle as well as both ends, in the original language order.
    middle = tokens[6:-6]
    return tokens[:6] + [middle[(2 * i + 1) * len(middle) // 24] for i in range(12)] + tokens[-6:]


def _matching_counts(text, query, pairs):
    """Keep counts only for query terms. No dictionary of every bigram in every page."""
    text = text.casefold()
    words = _WORD.findall(text)
    spans = _CJK.findall(text)
    length = len(words) + sum(max(1, len(span) - 1) for span in spans)
    matches = Counter(word for word in words if word in query)
    if not spans or not pairs:
        return length, matches
    if len(pairs) <= 32:
        # C's substring counter avoids allocating one string for every bigram.
        # A repeated character can overlap ("哈哈哈" has two "哈哈" occurrences).
        for term in pairs:
            if term not in text:
                continue
            if len(term) == 1:
                count = spans.count(term)
            elif term[0] == term[1]:
                count = sum(1 for _ in re.finditer(f"(?={term})", text))
            else:
                count = text.count(term)
            if count:
                matches[term] = count
    else:
        for span in spans:
            for index in range(max(1, len(span) - 1)):
                token = span[index:index + 2]
                if token in query:
                    matches[token] += 1
    return length, matches


def rank_texts(query: str, texts: list[str]) -> list[tuple[int, float]]:
    """Sparse BM25, retaining the original corpus statistics and stable tie order."""
    query_terms = set(terms(query))
    if not query_terms or not texts:
        return []
    pairs = tuple(term for term in query_terms if not term.isascii())
    hits, frequencies = [], Counter()
    total_length = 0
    for index, text in enumerate(texts):
        length, counts = _matching_counts(text, query_terms, pairs)
        total_length += length
        if counts:
            frequencies.update(counts.keys())
            hits.append((index, length, counts))
    average = total_length / len(texts) or 1
    idf = {term: math.log(1 + (len(texts) - count + 0.5) / (count + 0.5))
           for term, count in frequencies.items()}
    scores = []
    for index, length, counts in hits:
        penalty = 1.2 * (0.25 + 0.75 * length / average)
        score = math.fsum(idf[term] * count * 2.2 / (count + penalty) for term, count in counts.items())
        scores.append((index, score))
    return sorted(scores, key=lambda entry: (-entry[1], entry[0]))
