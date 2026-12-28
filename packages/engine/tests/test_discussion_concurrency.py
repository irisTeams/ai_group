"""Cancellation of bounded peer review must not dispatch queued participants."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from autogen_ext.models.replay import ReplayChatCompletionClient
from app.services.discussion.debate_service import DiscussionService


class ReviewConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_stops_all_active_reviewers_and_never_dispatches_queued_ones(self):
        service = DiscussionService(None)
        ids = [f'model-{n}' for n in range(6)]
        service._model_map = {mid: SimpleNamespace(name=mid) for mid in ids}
        service._claim_prefixes = {mid: f'P{index}' for index, mid in enumerate(ids, 1)}
        service._clients = {mid: ReplayChatCompletionClient(['unused']) for mid in ids}
        proposals = [{'model_id': mid, 'model_name': mid, 'msg_id': mid, 'content': 'Synthetic proposal', 'angle': 'Synthetic angle',
                      'discussion': {'claims': []}} for mid in ids]
        calls, reached, release = [], asyncio.Event(), asyncio.Event()
        async def call(**kwargs):
            calls.append(kwargs['model_id'])
            if len(calls) == 3:
                reached.set()
            await release.wait()
            return {'status': 'cancelled'}
        try:
            with patch.object(service, '_call_agent', side_effect=call):
                task = asyncio.create_task(service._run_debate_phase('bounded-review', 'Review', proposals))
                await asyncio.wait_for(reached.wait(), 3)
                service.cancel_session('bounded-review')
                release.set()
                self.assertEqual(await asyncio.wait_for(task, 3), [])
            self.assertEqual(calls, ids[:3])
        finally:
            release.set()
            DiscussionService._cancelled_sessions.discard(('bounded-review', None))
            await service.close()
