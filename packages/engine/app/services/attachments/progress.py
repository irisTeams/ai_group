"""Small durable file progress snapshots, with no document body or credentials."""
import asyncio
import logging
from datetime import datetime
from sqlalchemy import select
from app.models.research import ResearchRun

logger = logging.getLogger(__name__)


class ReadingProgress:
    def __init__(self, factory, run_id=None):
        self.factory, self.run_id = factory, run_id
        self.lock = asyncio.Lock()
        self.revision = 0
        self.documents = {}

    async def update(self, item, stage, *, completed=0, total=0, cached=0, status='running', detail=''):
        if not self.factory or not self.run_id:
            return
        async with self.lock:
            previous = self.documents.get(item.id)
            stages = ('text', 'visual', 'summary')
            if previous and stages.index(previous['stage']) > stages.index(stage):
                return
            value = {'id': item.id, 'name': item.filename, 'stage': stage,
                'completed': completed, 'total': total, 'cached': cached, 'status': status, 'detail': detail}
            if self.documents.get(item.id) == value:
                return
            self.revision += 1
            self.documents[item.id] = value
            payload = {'revision': self.revision, 'updated_at': datetime.now().isoformat(),
                       'documents': list(self.documents.values())}
            try:
                async with asyncio.timeout(2):
                    async with self.factory() as db:
                        run = await db.scalar(select(ResearchRun).where(ResearchRun.id == self.run_id).with_for_update())
                        if run is None or run.status not in ('queued', 'running'):
                            return
                        run.stats = {**(run.stats or {}), 'reading': payload}
                        session_id = run.session_id
                        await db.commit()
                    from app.services.discussion.stream_hub import StreamHub
                    await StreamHub.put(session_id, {'type': 'file_progress', 'progress': payload}, run_id=self.run_id)
            except Exception as error:
                # Telemetry must never cause a paid operation to be retried.
                logger.warning('Reading progress unavailable: %s', type(error).__name__)
