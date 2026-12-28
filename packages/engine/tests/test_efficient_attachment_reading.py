"""Offline replay of the desktop incident: many decorative PDF pages, six readers."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from autogen_core import CancellationToken
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.core.database import Base
from app.models.attachments import AttachmentReadCache, ChatAttachment
from app.services.attachments.pdf_layout import inspect_pdf
from app.services.attachments.reading import AttachmentReader, FileReadingError
from app.services.attachments.extractors import extract_document
from app.services.discussion.context import count_tokens
from test_attachment_reading import document, model, reply
from tests.pdf_fixture import image_at, make_pdf, mixed_pdf, text_at


class LayoutTests(unittest.TestCase):
    def test_seventy_two_pages_of_text_and_tables_only_read_two_figures(self):
        layout = inspect_pdf(mixed_pdf())
        self.assertEqual([p['number'] for p in layout if p['visual']], [2, 60])
        self.assertFalse(any(p['required'] for p in layout))
        text = extract_document('plan.pdf', mixed_pdf())
        self.assertEqual(text.count('可按需补充识别'), 2)
        self.assertIn('Page 72:', text)

    def test_diagrams_bars_blank_scan_and_repeated_small_logo(self):
        header = text_at('This page has a complete text layer with sufficient content.') + image_at(50, 712, 70, 70)
        diagonal = "150 150 m 300 300 l S"
        bars = "".join(f"0 .4 .8 rg {150 + n * 80} 292 50 {150 + n * 40} re f\n" for n in range(3))
        layout = inspect_pdf(make_pdf([header + diagonal, header + bars, header, "", image_at(0, 0, 595, 842)]))
        self.assertEqual([p['visual'] for p in layout], [True, True, False, False, True])
        self.assertTrue(layout[3]['blank'])
        self.assertTrue(layout[4]['required'])


class SharedReadingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.models = [model(True) for _ in range(6)]
        for n, item in enumerate(self.models):
            item.id, item.name, item.context_window = f'model-{n}', f'Model {n}', 131072
        self.client = SimpleNamespace(create=AsyncMock(return_value=reply('Facts and source positions retained.')))
        self.clients = {item.id: self.client for item in self.models}
        self.reader = AttachmentReader(None, self.models, clients=self.clients)
        self.reader.loaded = True

    async def prepare(self, items, reader=None, question='Analyze all requirements', phase='proposal', capacity=40000):
        reader = reader or self.reader
        return await asyncio.gather(*(reader.prepare(items, question, current, self.client, None,
            phase, capacity, CancellationToken()) for current in self.models))

    async def test_six_models_share_two_page_reads_and_later_phases(self):
        data = mixed_pdf()
        item = document('Old extraction incorrectly labelled every border a diagram.', 'plan.pdf', data)
        active = maximum = 0
        async def response(*args, **kwargs):
            nonlocal active, maximum
            active += 1
            maximum = max(maximum, active)
            await asyncio.sleep(.01)
            active -= 1
            return reply('The figure contains a dependency between A and B.')
        self.client.create.side_effect = response
        results = await self.prepare([item])
        await self.prepare([item], phase='aggregation')
        self.assertEqual(self.client.create.await_count, 2)
        self.assertEqual(maximum, 2)
        self.assertTrue(all('Page 72:' in text and stats[0]['coverage'] == 'complete' for text, stats in results))

    async def test_shared_neutral_notes_cover_every_segment_and_bound_six_inputs(self):
        text = 'BEGIN 4173\n' + 'Requirement with a constraint and source position.\n' * 6000 + '\nEND 763512'
        results = await self.prepare([document(text)])
        calls = self.client.create.await_args_list
        supplied = '\n'.join(str(call.args[0][-1].content) for call in calls)
        self.assertIn('BEGIN 4173', supplied)
        self.assertIn('END 763512', supplied)
        segments = results[0][1][0]['total_parts']
        self.assertEqual(len(calls), segments)
        self.assertGreater(segments, 1)
        self.assertTrue(all('不替其他模型作判断' in call.args[0][0].content for call in calls))
        self.assertTrue(all(stats[0]['shared'] and stats[0]['mode'] == 'traversal' for _, stats in results))
        self.assertLess(sum(count_tokens(body) for body, _ in results), count_tokens(text))
        await self.prepare([document(text)], phase='review')
        self.assertEqual(self.client.create.await_count, segments)

    async def test_optional_page_failure_is_shared_partial_not_six_retries(self):
        self.client.create.side_effect = TimeoutError()
        data = mixed_pdf(3, (2,))
        results = await self.prepare([document('', 'plan.pdf', data)])
        self.assertEqual(self.client.create.await_count, 1)
        self.assertTrue(all(stats[0]['coverage'] == 'partial' for _, stats in results))
        self.assertTrue(all('Page 3:' in body and '未识别内容' in body for body, _ in results))

    async def test_missing_scan_text_is_actionable_and_failure_not_fanned_out(self):
        self.client.create.side_effect = TimeoutError()
        item = document('', 'scan.pdf', mixed_pdf(1, (1,), scanned=True))
        results = await asyncio.gather(*(self.reader.prepare([item], 'Read', m, self.client, None, 'chat', 10000)
            for m in self.models), return_exceptions=True)
        self.assertTrue(all(isinstance(value, FileReadingError) for value in results))
        self.assertEqual(self.client.create.await_count, 1)

    async def test_cancel_stops_owned_siblings_and_never_reports_complete(self):
        started = asyncio.Event()
        active = 0
        async def pending(*args, **kwargs):
            nonlocal active
            active += 1
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                active -= 1
        self.client.create.side_effect = pending
        self.reader.progress.update = AsyncMock()
        task = asyncio.create_task(self.reader.prepare([document('', 'scan.pdf', mixed_pdf(2, (1, 2), scanned=True))],
            'Read', self.models[0], self.client, None, 'chat', 10000))
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        self.assertEqual(active, 0)
        self.assertFalse(any(call.kwargs.get('status') == 'complete' for call in self.reader.progress.update.await_args_list))

    async def test_output_truncation_is_not_reused_as_success(self):
        truncated = reply('Partial figure facts')
        truncated.finish_reason = 'length'
        self.client.create.return_value = truncated
        data = mixed_pdf(3, (2,))
        results = await self.prepare([document('', 'plan.pdf', data)])
        self.assertEqual(self.client.create.await_count, 1)
        self.assertNotIn('Partial figure facts', results[0][0])
        self.assertEqual(results[0][1][0]['coverage'], 'partial')


class PersistentReadingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.engine = create_async_engine('sqlite+aiosqlite:///' + Path(self.folder.name, 'cache.db').as_posix())
        @event.listens_for(self.engine.sync_engine, 'connect')
        def pragmas(connection, _):
            connection.execute('PRAGMA foreign_keys=ON')
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.item = ChatAttachment(id='file', filename='plan.pdf', kind='document', size=100,
            mime_type='application/pdf', data=mixed_pdf(3, (2,)), text='legacy')
        async with self.factory() as db:
            db.add(self.item)
            await db.commit()
        self.model = model(True)
        self.client = SimpleNamespace(create=AsyncMock(return_value=reply('Figure facts.')))

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.folder.cleanup()

    async def read(self, question='Analyze all', token=None):
        reader = AttachmentReader(self.factory, [self.model])
        return await reader.prepare([self.item], question, self.model, self.client, None, 'chat', 12000, token)

    async def test_restart_reuses_success_invalidates_content_and_model_cascades_delete(self):
        await self.read()
        await self.read('Compare all')
        self.assertEqual(self.client.create.await_count, 1)  # Page facts are question independent.
        self.model.model_name = 'another-model'
        await self.read()
        self.assertEqual(self.client.create.await_count, 2)
        self.item.data = mixed_pdf(4, (2,))
        await self.read()
        self.assertEqual(self.client.create.await_count, 3)
        async with self.factory() as db:
            self.assertEqual(len((await db.scalars(select(AttachmentReadCache))).all()), 3)
            await db.delete(await db.get(ChatAttachment, self.item.id))
            await db.commit()
            self.assertEqual((await db.scalars(select(AttachmentReadCache))).all(), [])

    async def test_cancelled_and_empty_results_never_enter_persistent_cache(self):
        self.client.create.return_value = reply('')
        await self.read()
        async with self.factory() as db:
            self.assertEqual((await db.scalars(select(AttachmentReadCache))).all(), [])
        self.client.create.return_value = reply('Complete facts')
        token = CancellationToken()
        token.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await self.read(token=token)
        await self.read()
        self.assertEqual(self.client.create.await_count, 2)


if __name__ == '__main__':
    unittest.main()
