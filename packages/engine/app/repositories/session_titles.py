"""Call mutation helpers while holding the session row lock."""
from sqlalchemy import func, select, update

from app.models.orm import Session, SessionMessage
from app.models.session_title import SessionTitleJob


async def queue_title(db, session, message, model_id):
    if session.title != "新讨论" or await db.get(SessionTitleJob, session.id):
        return
    count = await db.scalar(select(func.count()).select_from(SessionMessage).where(
        SessionMessage.session_id == session.id, SessionMessage.type == "user"))
    if count == 1:
        db.add(SessionTitleJob(session_id=session.id, question_id=message.id, model_id=model_id))
        await db.flush()


async def mark_title_manual(db, session_id):
    job = await db.get(SessionTitleJob, session_id)
    if job:
        job.status = "manual"
    else:
        db.add(SessionTitleJob(session_id=session_id, status="manual"))
    await db.flush()


async def title_snapshots(db, session_ids):
    if not session_ids:
        return {}
    # Reading the title and job separately can pair an old title with a newly
    # completed status. Clients would then stop polling the still-default title.
    rows = await db.execute(select(Session.id, Session.title,
        func.coalesce(SessionTitleJob.status, "idle").label("title_status"))
        .outerjoin(SessionTitleJob, SessionTitleJob.session_id == Session.id)
        .where(Session.id.in_(session_ids)))
    return {row["id"]: dict(row) for row in rows.mappings()}


async def save_generated_title(db, session_id, title):
    # Same lock order as manual rename and message acceptance. Late results cannot
    # overwrite a manual rename, even if the user renamed it back to 新讨论.
    session = await db.scalar(select(Session).where(Session.id == session_id).with_for_update())
    if not session:
        return False
    job = await db.get(SessionTitleJob, session_id)
    if not job or job.status != "running":
        return False
    if session.title != "新讨论":
        job.status = "manual"
        return False
    await db.execute(update(Session).where(Session.id == session_id).values(
        title=title, updated_at=Session.updated_at))
    job.status = "complete"
    return True


async def recover_title_jobs(db):
    # A restart loses frozen credentials. Do not replay paid requests with changed
    # settings; leave the existing title available for manual rename.
    await db.execute(update(SessionTitleJob).where(
        SessionTitleJob.status.in_(("pending", "running"))).values(status="failed"))
    await db.commit()
