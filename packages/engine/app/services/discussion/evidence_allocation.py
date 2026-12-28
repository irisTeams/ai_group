"""Fit recorded evidence fairly, without a fixed cap below model capacity."""
from collections import defaultdict, deque

from app.services.discussion.context import count_tokens
from app.services.web_search.research import evidence_context, render_evidence_records, serialize_evidence_record


def balanced_sources(sources, preferred_ids=()):
    # Bring cited records forward within the allowed pool. Preserve rank among
    # peers and rotate researchers, with local material first on ties.
    groups = defaultdict(deque)
    for source in sorted(sources, key=lambda item: item["id"] not in preferred_ids):
        groups[(source.get('kind', 'web'), source.get('model_id', ''))].append(source)
    keys = sorted(groups, key=lambda key: (groups[key][0]["id"] not in preferred_ids, key[0] == 'web'))
    while any(groups.values()):
        for key in keys:
            if groups[key]:
                yield groups[key].popleft()


def _line_tokens(record: str) -> int:
    return count_tokens(record + "\n")


def _fit_record(source, capacity, measure=_line_tokens):
    """Include JSON escaping and metadata in the charge for each prefix."""
    text = source["excerpt"]
    # A short complete record may fit even when the truncation flag would not.
    if measure(serialize_evidence_record(source)) <= capacity:
        return source
    low, high = 0, len(text) - 1
    while low < high:
        middle = (low + high + 1) // 2
        if measure(serialize_evidence_record(source, middle)) <= capacity:
            low = middle
        else:
            high = middle - 1
    if not text[:low].strip():
        return None
    return {**source, "excerpt": text[:low], "_truncated": True}


def fit_evidence(sources, capacity, *, preferred_ids=()):
    sources = list({source['id']: source for source in sources if source.get('excerpt', '').strip()}.values())
    if not sources or capacity <= 0:
        return [], ''
    complete = evidence_context(sources, max_chars=None)
    if count_tokens(complete) <= capacity:
        return sources, complete

    # The safety instructions and enclosure are paid once per request, not
    # once per record. Reserve useful excerpts before lending unused capacity.
    remaining = capacity - count_tokens(render_evidence_records([]))
    plan = []
    for source in balanced_sources(sources, preferred_ids):
        if remaining <= 0:
            break
        fixed = _line_tokens(serialize_evidence_record(source, 0))
        full = _line_tokens(serialize_evidence_record(source))
        if min(fixed, full) > remaining and plan:
            continue
        floor = min(full, fixed + 120)
        if floor <= remaining:
            plan.append((source, floor, full))
            remaining -= floor
        elif not plan:
            # Even a single short quote can matter. At this boundary measure
            # the complete packet exactly, including token merges at newlines.
            one = _fit_record(source, capacity, lambda line: count_tokens(render_evidence_records([line])))
            if one:
                return [one], evidence_context([one], max_chars=None)

    selected = []
    for index, (source, floor, full) in enumerate(plan):
        quota = floor + remaining // (len(plan) - index)
        candidate = source if full <= quota else _fit_record(source, quota)
        remaining += floor
        if candidate:
            selected.append(candidate)
            remaining -= full if candidate is source else _line_tokens(serialize_evidence_record(candidate))
    rendered = evidence_context(selected, max_chars=None) if selected else ""
    # The final tokenizer is authoritative, including cross-record boundaries.
    while selected and count_tokens(rendered) > capacity:
        last = selected.pop()
        prefix = [serialize_evidence_record(item) for item in selected]
        corrected = _fit_record(last, capacity, lambda line: count_tokens(render_evidence_records([*prefix, line])))
        if corrected:
            selected.append(corrected)
        rendered = evidence_context(selected, max_chars=None) if selected else ""
    return selected, rendered
