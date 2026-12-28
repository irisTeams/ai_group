"""Route independent reviews and author replies using visible, linked material."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
import re
import unicodedata

from app.services.discussion.citations import rewrite_citations
from app.services.web_search.providers import source_key


REVIEW_SCHEDULE = "cross-review-v1"
# Signals select questions worth checking. They never decide which answer is true.
_AMOUNT = re.compile(
    r"(?<![\w.])(\d{1,12}(?:\.\d{1,6})?)\s*(万元|元|%|小时|分钟|天|周|个月|年|人|次|GB|MB)",
    re.ASCII | re.IGNORECASE,
)
_OPTION = re.compile(
    r"(?:方案|选项|选择|改用|推荐|采用|首选|优先选|option\s+|choose\s+)"
    r"\s*([a-z甲乙丙丁戊己庚辛壬癸]|\d{1,3})(?![a-z0-9])", re.IGNORECASE,
)


def evidence_groups(sources: list[dict]) -> dict[str, str]:
    """Repeated pages, passages of one document and copied excerpts are one origin."""
    origins, excerpts = {}, {}
    parents = {}

    def root(key):
        while key != parents[key]:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    for source in sources:
        key = source["id"]
        kind = source.get("kind", "web")
        if kind == "web" and source.get("url"):
            origin = source_key(source["url"])
        elif kind == "document":
            origin = (source.get("locator") or {}).get("doc_id") or key
        else:
            origin = key
        parents[key] = origins.setdefault((kind, origin), key)
        excerpt = source.get("excerpt", "").strip()
        if excerpt:
            original = excerpts.setdefault(excerpt, key)
            parents[root(key)] = root(original)
    return {key: root(key) for key in parents}


@dataclass
class _Profile:
    values: dict[str, set[Decimal]]
    options: set[str]
    evidence: set[str]

    @classmethod
    def from_claims(cls, claims, groups):
        values, options, evidence = defaultdict(set), set(), set()
        for item in claims:
            text = unicodedata.normalize("NFKC", item["text"]).casefold()
            for number, unit in _AMOUNT.findall(text):
                value = Decimal(number)
                if unit == "万元":
                    value, unit = value * 10000, "元"
                values[unit].add(value)
            if item.get("kind") == "建议":
                options.update(_OPTION.findall(text))
            evidence.update(groups[key] for key in item.get("source_ids", ()) if key in groups)
        return cls(values, options, evidence)

    def differs(self, other) -> bool:
        return any(self.values[unit] != other.values[unit] for unit in self.values.keys() & other.values.keys())


def _focus(reviewer: _Profile | None, target: _Profile) -> tuple[int, str]:
    if reviewer is None:
        return 0, "assumptions"
    numbers = reviewer.differs(target)
    alternatives = bool(reviewer.options and target.options and reviewer.options != target.options)
    evidence = bool(reviewer.evidence and reviewer.evidence != target.evidence)
    focus = "quantities" if numbers else "options" if alternatives else "sources" if evidence else "assumptions"
    return 4 * numbers + 3 * alternatives + 2 * evidence, focus


def _minimum_cost_columns(costs: list[list[int]]) -> list[int]:
    """Rectangular Hungarian assignment. Each row receives one distinct column."""
    rows, columns = len(costs), len(costs[0])
    row_price, col_price = [0] * (rows + 1), [0] * (columns + 1)
    owner, previous = [0] * (columns + 1), [0] * (columns + 1)
    for row in range(1, rows + 1):
        owner[0] = row
        column = 0
        gaps = [float("inf")] * (columns + 1)
        visited = set()
        while owner[column]:
            visited.add(column)
            current = owner[column]
            for candidate in range(1, columns + 1):
                if candidate in visited:
                    continue
                cost = costs[current - 1][candidate - 1] - row_price[current] - col_price[candidate]
                if cost < gaps[candidate]:
                    gaps[candidate] = cost
                    previous[candidate] = column
            delta, next_column = min((gaps[j], j) for j in range(1, columns + 1) if j not in visited)
            for j in range(columns + 1):
                if j in visited:
                    row_price[owner[j]] += delta
                    col_price[j] -= delta
                else:
                    gaps[j] -= delta
            column = next_column
        while column:
            owner[column] = owner[previous[column]]
            column = previous[column]
    assigned = [0] * rows
    for column, row in enumerate(owner[1:]):
        if row:
            assigned[row - 1] = column
    return assigned


@dataclass(frozen=True)
class ReviewAssignment:
    reviewer_id: str
    target_id: str
    focus: str


def plan_reviews(reviewers: list[str], proposals: list[dict], groups: dict[str, str], *,
                 round_number: int = 1) -> list[ReviewAssignment]:
    """Every successful author is an eligible reviewer. Others can fill additional slots."""
    if len(reviewers) < 2 or not proposals:
        return []
    seats = {mid: index for index, mid in enumerate(reviewers)}
    profiles = {p["model_id"]: _Profile.from_claims(p.get("discussion", {}).get("claims", []), groups)
                for p in proposals}
    targets = list(profiles)
    pairs = {(mid, target): _focus(profiles.get(mid), profile)
             for mid in reviewers for target, profile in profiles.items() if mid != target}
    count = len(reviewers)
    scale = count * count + 1
    stride = 1 + (round_number - 1) % (count - 1)

    def cost(mid, target):
        if mid == target:
            return 10 * count * scale
        # Rotate otherwise equivalent pairs across turns. The largest possible
        # total tie penalty is smaller than a single point of assignment value.
        distance = (seats[target] - seats[mid] - stride) % count
        return distance - scale * pairs[mid, target][0]

    matched = _minimum_cost_columns([[cost(mid, target) for mid in reviewers] for target in targets])
    assigned = {reviewers[index]: target for index, target in zip(matched, targets)}
    visits = Counter(assigned.values())
    for mid in reviewers:
        if mid in assigned:
            continue
        candidates = [target for target in targets if target != mid]
        if candidates:
            assigned[mid] = min(candidates, key=lambda target: (visits[target], cost(mid, target)))
            visits[assigned[mid]] += 1
    return [ReviewAssignment(mid, assigned[mid], pairs[mid, assigned[mid]][1]) for mid in reviewers if mid in assigned]


@dataclass
class ResponsePlan:
    author_id: str
    priority: str
    targets: list[dict]
    objections: list[dict]


def _issue_priority(claim, objections, groups):
    original = _Profile.from_claims([claim], groups)
    evidence = False
    quantities = False
    for item in objections:
        peer = _Profile.from_claims([item], groups)
        evidence |= bool(peer.evidence - original.evidence)
        quantities |= original.differs(peer)
    if evidence:
        return 3, "additional_source"
    if quantities:
        return 2, "quantities"
    if claim["kind"] == "事实":
        return 1, "fact"
    return 0, "reasoning"


def plan_responses(claims: list[dict], challenges: list[dict], groups: dict[str, str], *,
                   round_number: int = 1) -> list[ResponsePlan]:
    """Rank each author by their strongest open issue, never by the number of reviewers."""
    issues = defaultdict(list)
    for challenge in challenges:
        issues[challenge["claim_id"]].append(challenge)
    by_author = defaultdict(list)
    for claim in claims:
        objections = issues.get(claim["id"])
        if not objections:
            continue
        review_ids = list(dict.fromkeys(item["review_message_id"] for item in objections))
        target = {**claim, "review_message_ids": review_ids}
        unique = {}
        for item in objections:
            text = rewrite_citations(item["text"], lambda key: f"[{groups.get(key, key)}]")
            unique.setdefault(" ".join(text.split()), item)
        priority, reason = _issue_priority(claim, unique.values(), groups)
        by_author[claim["model_id"]].append((priority, reason, target, list(unique.values())))

    tiers = defaultdict(list)
    for mid, items in by_author.items():
        items.sort(key=lambda item: -item[0])
        priority, reason = items[0][:2]
        tiers[priority].append(ResponsePlan(mid, reason, [item[2] for item in items],
                                            [obj for item in items for obj in item[3]]))
    plans = []
    for priority in sorted(tiers, reverse=True):
        tier = tiers[priority]
        offset = (round_number - 1) % len(tier)
        plans.extend(tier[offset:] + tier[:offset])
    return plans
