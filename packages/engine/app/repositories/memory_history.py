"""History eligibility, including indirect references to withdrawn memories."""
from collections import defaultdict

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import aliased

from app.models.memory import MemoryItem, MemorySuppression, ProjectSession, utcnow
from app.models.orm import SessionMessage
from app.models.research import EvidenceItem, ResearchRun


RoundKey = tuple[str, int]


def _shareable_turn():
    def permitted(key):
        # MySQL's JSON boolean adapter maps missing keys to false. Check for
        # absence explicitly to preserve older snapshots and pre-run messages.
        value = ResearchRun.context_snapshot[key]
        return or_(value.as_string().is_(None), value.as_boolean().is_(True))

    return and_(permitted("memory_enabled"), permitted("history_shareable"))


def eligible_turn(statement):
    """A turn created with memory off stays private after the switch is re-enabled."""
    return (statement.outerjoin(ResearchRun, and_(ResearchRun.session_id == SessionMessage.session_id,
                                                 ResearchRun.round == SessionMessage.round))
            .where(_shareable_turn()))


async def suppressed_rounds(db, scope_keys, *, session_id=None):
    query = select(MemorySuppression.session_id, MemorySuppression.round).where(
        MemorySuppression.scope_key.in_(scope_keys))
    if session_id:
        query = query.where(MemorySuppression.session_id == session_id)
    values = {(sid, number) for sid, number in await db.execute(query)}
    expired = await db.scalars(select(MemoryItem.sources).where(
        MemoryItem.scope_key.in_(scope_keys), MemoryItem.status.in_(("confirmed", "archived")),
        MemoryItem.expires_at <= utcnow()))
    values.update((source["session_id"], source["round"]) for sources in expired for source in sources
                  if source.get("session_id") and source.get("round")
                  and (not session_id or source["session_id"] == session_id))
    return values


async def private_project_rounds(db, project_id: str, *, session_id=None) -> set[RoundKey]:
    """Keep private turns and later paraphrases within their original chat."""
    statement = (select(ResearchRun.session_id, ResearchRun.round)
                 .join(ProjectSession, ProjectSession.session_id == ResearchRun.session_id)
                 .where(ProjectSession.project_id == project_id,
                        or_(ProjectSession.use_memory.is_(False), ~_shareable_turn())))
    if session_id:
        statement = statement.where(ResearchRun.session_id != session_id)
    return {(sid, number) for sid, number in await db.execute(statement)}


async def expand_history_exclusions(db, project_id: str | None, blocked: set[RoundKey], *,
                                    session_id: str | None = None) -> set[RoundKey]:
    """Follow references across project history and same-chat model inputs.

    Only round numbers are read, never message text or evidence excerpts. A
    withdrawn source may have been paraphrased in several successive answers.
    Scope the graph before traversing it and stop at unconnected rounds.
    """
    if not blocked or not (project_id or session_id):
        return blocked
    children: dict[RoundKey, set[RoundKey]] = defaultdict(set)
    if project_id:
        cross = (select(EvidenceItem.locator["session_id"].as_string(),
                        EvidenceItem.locator["round"].as_integer(), ResearchRun.session_id, ResearchRun.round)
                 .select_from(EvidenceItem)
                 .join(ResearchRun, ResearchRun.id == EvidenceItem.run_id)
                 .join(ProjectSession, ProjectSession.session_id == ResearchRun.session_id)
                 .where(ProjectSession.project_id == project_id, EvidenceItem.kind == "history"))
        async for source, previous, sid, number in await db.stream(cross.execution_options(yield_per=512)):
            if source and previous:
                children[source, previous].add((sid, number))

    included = SessionMessage.metadata_["context"]["included_history_rounds"]
    local = (select(SessionMessage.session_id, SessionMessage.round, included)
             .where(SessionMessage.type == "ai").order_by(SessionMessage.session_id, SessionMessage.round))
    if project_id:
        local = local.join(ProjectSession, ProjectSession.session_id == SessionMessage.session_id).where(
            ProjectSession.project_id == project_id)
    else:
        local = local.where(SessionMessage.session_id == session_id)
    excluded: dict[str, set[int]] = defaultdict(set)
    for sid, number in blocked:
        excluded[sid].add(number)
    pending = list(blocked)

    def follow_project_links(key):
        for sid, number in children.pop(key, ()):
            if number not in excluded[sid]:
                excluded[sid].add(number)
                pending.append((sid, number))

    # Same-chat references only point backwards. Process affected sessions in
    # round order instead of materializing a quadratic graph of overlapping
    # context windows. A new cross-chat reference starts the next pass.
    while pending:
        affected = set()
        while pending:
            key = pending.pop()
            affected.add(key[0])
            follow_project_links(key)
        sessions = sorted(affected)
        for start in range(0, len(sessions), 250):
            query = local.where(SessionMessage.session_id.in_(sessions[start:start + 250]))
            async for sid, number, previous in await db.stream(query.execution_options(yield_per=64)):
                if number in excluded[sid] or not isinstance(previous, list):
                    continue
                if not excluded[sid].isdisjoint(previous):
                    excluded[sid].add(number)
                    follow_project_links((sid, number))
    return {(sid, number) for sid, numbers in excluded.items() for number in numbers}


async def excluded_memory_rounds(db, project, session_id=None, *, enabled=True):
    """Older answers may reproduce a forgotten fact even outside its source round.

    Look up only affected round keys via the existing evidence index. The model
    never receives a historical answer generated with a now-withdrawn memory.
    This does not delete the user's original chats or alter run audit records.
    """
    statement = (select(ResearchRun.session_id, ResearchRun.round)
                 .join(EvidenceItem, EvidenceItem.run_id == ResearchRun.id))
    if project:
        statement = statement.join(ProjectSession, ProjectSession.session_id == ResearchRun.session_id).where(
            ProjectSession.project_id == project.id)
    else:
        statement = statement.where(ResearchRun.session_id == session_id)
    if enabled:
        # Forgotten entries are tombstones, so we can check the small indexed
        # memory table before scanning potentially years of evidence records.
        scopes = ["personal", project.id] if project else ["personal"]
        now = utcnow()
        unavailable = [MemoryItem.status != "confirmed", MemoryItem.expires_at <= now]
        if project and not project.include_personal:
            unavailable.append(MemoryItem.scope_key == "personal")
        elif project:
            local = aliased(MemoryItem)
            same_topic = select(local.id).where(
                local.scope_key == project.id, local.active_topic == MemoryItem.active_topic,
                local.status == "confirmed", or_(local.expires_at.is_(None), local.expires_at > now)).exists()
            unavailable.append(and_(MemoryItem.scope_key == "personal", same_topic))
        # A corrected item keeps its ID. Answers produced with the previous
        # version can repeat the old value even without a source message.
        affected = and_(MemoryItem.scope_key.in_(scopes),
                        or_(MemoryItem.version > 1, and_(MemoryItem.status != "candidate", or_(*unavailable))))
        if not await db.scalar(select(MemoryItem.id).where(affected).limit(1)):
            return set()
        statement = (statement.join(MemoryItem, MemoryItem.id == EvidenceItem.locator["record_id"].as_string())
                     .where(EvidenceItem.kind == "memory", MemoryItem.scope_key.in_(scopes),
                            EvidenceItem.locator["record_type"].as_string() == "memory",
                            or_(*unavailable, EvidenceItem.locator["version"].as_integer() != MemoryItem.version)))
    else:
        statement = statement.where(EvidenceItem.kind.in_(("memory", "history")))
    return {(sid, number) for sid, number in await db.execute(statement.distinct())}
