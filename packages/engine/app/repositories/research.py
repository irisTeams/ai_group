"""Evidence persistence and access to the run's search configuration."""
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.research import EvidenceItem, SearchTrace, ResearchRun
from app.repositories.search_settings import get_search_settings


def evidence_public(item: EvidenceItem) -> dict:
    return {"id": item.id, "run_id": item.run_id, "search_id": item.search_id,
            "model_id": item.model_id, "kind": item.kind, "title": item.title,
            "url": item.url, "excerpt": item.excerpt, "published_at": item.published_at,
            "retrieved_at": item.retrieved_at.isoformat(), "locator": item.locator or {}}


def ranked_evidence(items) -> list[dict]:
    """Restore relevance within each run and source type, preserving all other slots.

    Evidence IDs are hashes, and database timestamps can be identical. Neither
    reflects the order chosen by the retriever. Old records have no rank.
    """
    sources = [evidence_public(item) for item in items]
    positions = defaultdict(list)
    for index, source in enumerate(sources):
        if source["model_id"] == "shared" and isinstance(source["locator"].get("retrieval_rank"), int):
            positions[(source["run_id"], source["kind"])].append(index)
    for slots in positions.values():
        ordered = sorted((sources[i] for i in slots), key=lambda item: item["locator"]["retrieval_rank"])
        for index, source in zip(slots, ordered):
            sources[index] = source
    return sources


def trace_public(trace: SearchTrace) -> dict:
    return {"id": trace.id, "run_id": trace.run_id, "model_id": trace.model_id,
            "message_id": trace.message_id, "phase": trace.phase, "query": trace.query,
            "provider": trace.provider, "status": trace.status, "error": trace.error,
            "result_count": trace.result_count, "elapsed_ms": trace.elapsed_ms,
            "created_at": trace.created_at.isoformat()}


async def session_research(db: AsyncSession, session_id: str, *, rounds: list[int] | None = None) -> dict:
    from app.repositories.message_edits import visible_run
    from app.models.run_budget import RunUsage
    from app.services.discussion.budget import usage_summary
    statement = select(ResearchRun).where(ResearchRun.session_id == session_id, visible_run())
    if rounds is not None:
        statement = statement.where(ResearchRun.round.in_(rounds))
    runs = list(await db.scalars(statement.order_by(ResearchRun.round)))
    if not runs:
        return {"runs": [], "searches": [], "sources": []}
    ids = [run.id for run in runs]
    traces = (await db.scalars(select(SearchTrace).where(SearchTrace.run_id.in_(ids))
                              .order_by(SearchTrace.created_at, SearchTrace.id))).all()
    sources = (await db.scalars(select(EvidenceItem).where(EvidenceItem.run_id.in_(ids))
                               .order_by(EvidenceItem.retrieved_at, EvidenceItem.id))).all()
    usage = (await db.scalars(select(RunUsage).where(RunUsage.run_id.in_(ids))
                             .order_by(RunUsage.created_at, RunUsage.id))).all()
    by_run = {run_id: [] for run_id in ids}
    for item in usage:
        by_run[item.run_id].append(item)
    return {"runs": [{"id": run.id, "round": run.round, "mode": run.mode,
                      "status": run.status, "options": run.options,
                      "stats": {**(run.stats or {}), **({"usage": usage_summary(by_run[run.id], run.options["budget"])}
                                if run.options.get("budget") else {})},
                      "context_snapshot": run.context_snapshot, "error": run.error,
                      "created_at": run.created_at.isoformat(),
                      "finished_at": run.finished_at.isoformat() if run.finished_at else None}
                     for run in runs],
            "searches": [trace_public(trace) for trace in traces],
            "sources": ranked_evidence(sources)}
