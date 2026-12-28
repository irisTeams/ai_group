"""Provider waits are bounded without paid retries, and ledger status stays truthful."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from autogen_core.models import UserMessage
from tests import test_budgets as fixtures
from test_attachment_reading import reply


class TimeoutTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.BudgetTests.asyncSetUp
    asyncTearDown = fixtures.BudgetTests.asyncTearDown
    ledger = fixtures.BudgetTests.ledger
    rows = fixtures.BudgetTests.rows

    async def test_create_timeout_is_failed_not_cancelled_and_never_retried(self):
        budget = await self.ledger()
        async def pending(*args, **kwargs):
            await asyncio.Event().wait()
        raw = SimpleNamespace(create=AsyncMock(side_effect=pending))
        with patch('app.services.discussion.timeouts.call_timeout', return_value=.03):
            with self.assertRaises(TimeoutError):
                await budget.wrap(raw, 'one', 'file_reading', 32768).create([UserMessage(content='synthetic', source='user')])
        self.assertEqual(raw.create.await_count, 1)
        row = (await self.rows(budget))[0]
        self.assertEqual(row.status, 'failed')
        self.assertIn('超时', row.reason)
        self.assertIsNone(row.input_tokens)

    async def check_stream(self, mode):
        budget = await self.ledger()
        closed = asyncio.Event()
        async def stream(*args, **kwargs):
            try:
                if mode == 'idle':
                    yield 'partial answer'
                    await asyncio.Event().wait()
                elif mode == 'heartbeat':
                    while True:
                        yield ''
                        await asyncio.sleep(.005)
                else:
                    yield 'complete'
                    yield reply('complete')
            finally:
                closed.set()
        raw = SimpleNamespace(create_stream=stream)
        chunks = []
        with patch('app.services.discussion.timeouts.call_timeout', return_value=.08), \
             patch('app.services.discussion.timeouts.MODEL_IDLE_TIMEOUT', .03):
            if mode == 'normal':
                chunks = [chunk async for chunk in budget.wrap(raw, 'one', 'chat', 32768).create_stream([UserMessage(content='synthetic', source='user')])]
            else:
                with self.assertRaises(TimeoutError):
                    async for chunk in budget.wrap(raw, 'one', 'chat', 32768).create_stream([UserMessage(content='synthetic', source='user')]):
                        chunks.append(chunk)
        self.assertTrue(closed.is_set())
        row = (await self.rows(budget))[0]
        self.assertEqual(row.status, 'complete' if mode == 'normal' else 'failed')
        if mode == 'idle':
            self.assertEqual(chunks, ['partial answer'])

    async def test_idle_stream_times_out_and_keeps_received_text(self):
        await self.check_stream('idle')

    async def test_heartbeat_cannot_bypass_overall_timeout(self):
        await self.check_stream('heartbeat')

    async def test_normal_stream_settles_and_closes(self):
        await self.check_stream('normal')
