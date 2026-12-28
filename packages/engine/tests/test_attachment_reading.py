"""Real file fixtures and simulated providers: extraction, coverage and cancellation."""
import asyncio
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

from autogen_core import CancellationToken, Image
from autogen_core.models import CreateResult, RequestUsage
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base
from app.models.attachments import AttachmentIndex, ChatAttachment
from app.services.attachments.extractors import extract_document
from app.services.attachments.reading import AttachmentReader, FileReadingError, split_text
from app.services.discussion.context import count_tokens
from app.services.discussion.model_response import EmptyModelResponse
from app.services.embedding.embedding_service import EmbeddingError
from app.services.parser.parsers import DocumentParseError
from tests.pdf_fixture import make_pdf


def reply(content='Evidence retained'):
    return CreateResult(content=content, finish_reason='stop', cached=False,
                        usage=RequestUsage(prompt_tokens=100, completion_tokens=10))


def document(text, filename='notes.txt', data=b'', id='file'):
    return SimpleNamespace(id=id, kind='document', filename=filename, text=text, data=data)


def model(vision=False):
    return SimpleNamespace(id='reader', name='Test Reader', model_name='mock', context_window=24000 if vision else 12000,
                           accepts_image=vision, api_base='http://127.0.0.1:1/v1')


class ExtractionTests(unittest.TestCase):
    def test_word_preserves_paragraph_table_and_tail(self):
        from docx import Document
        doc = Document()
        doc.add_paragraph('First constraint')
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).text, table.cell(0, 1).text = 'Budget', '4173'
        doc.add_paragraph('Last constraint')
        output = io.BytesIO()
        doc.save(output)
        text = extract_document('plan.docx', output.getvalue())
        self.assertLess(text.index('First constraint'), text.index('Budget | 4173'))
        self.assertLess(text.index('Budget | 4173'), text.index('Last constraint'))

    def test_excel_keeps_sheet_row_formula_and_last_cell(self):
        from openpyxl import Workbook
        workbook = Workbook()
        workbook.active.title = 'Costs'
        workbook.active.append(['Item', 'Cost'])
        workbook.active.append(['A', 4173])
        workbook.active.append(['Total', '=SUM(B2:B2)'])
        workbook.create_sheet('Notes')['C7'] = 'Last evidence'
        output = io.BytesIO()
        workbook.save(output)
        workbook.close()
        text = extract_document('costs.xlsx', output.getvalue())
        self.assertIn('工作表 Costs · 行 3', text)
        self.assertIn('=SUM(B2:B2)', text)
        self.assertIn('工作表 Notes · 行 7', text)
        self.assertIn('C: Last evidence', text)

    def test_presentation_reads_slide_and_speaker_notes(self):
        from pptx import Presentation
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = 'Release plan'
        slide.placeholders[1].text = 'Budget: 4173'
        slide.notes_slide.notes_text_frame.text = 'Do not miss the deadline'
        output = io.BytesIO()
        deck.save(output)
        text = extract_document('plan.pptx', output.getvalue())
        for phrase in ['幻灯片 1', 'Budget: 4173', 'Do not miss the deadline']:
            self.assertIn(phrase, text)

    def test_epub_follows_spine_order_not_archive_order(self):
        output = io.BytesIO()
        with ZipFile(output, 'w') as archive:
            archive.writestr('META-INF/container.xml', '<container><rootfile full-path="book/content.opf"/></container>')
            archive.writestr('book/content.opf', '<package xmlns="urn:epub"><manifest><item id="a" href="a.html"/><item id="b" href="b.html"/></manifest><spine><itemref idref="b"/><itemref idref="a"/></spine></package>')
            archive.writestr('book/a.html', '<p>second</p>')
            archive.writestr('book/b.html', '<p>first</p><script>hidden</script>')
        text = extract_document('book.epub', output.getvalue())
        self.assertLess(text.index('first'), text.index('second'))
        self.assertNotIn('hidden', text)

    def test_open_document_rtf_code_and_utf16(self):
        output = io.BytesIO()
        with ZipFile(output, 'w') as archive:
            archive.writestr('content.xml', '<document><p>Open document evidence</p></document>')
        self.assertIn('Open document evidence', extract_document('notes.odt', output.getvalue()))
        self.assertIn('RTF evidence', extract_document('notes.rtf', br'{\rtf1\ansi RTF evidence}'))
        self.assertIn('print(4173)', extract_document('main.py', b'print(4173)'))
        self.assertIn('中文约束', extract_document('notes.txt', '中文约束'.encode('utf-16')))
        self.assertGreater(count_tokens('<|endoftext|>'), 0)

    def test_invalid_containers_and_binary_text_fail_clearly(self):
        for suffix in ['docx', 'xlsx', 'xls', 'pptx', 'epub', 'odt', 'pdf', 'txt']:
            with self.subTest(suffix=suffix), self.assertRaises(DocumentParseError):
                extract_document('bad.' + suffix, b'\x00binary')


class ReadingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.reader = AttachmentReader(None)
        self.reader.loaded = True  # No credentials/network in synthetic tests.
        self.client = SimpleNamespace(create=AsyncMock(return_value=reply()))

    async def prepare(self, text, question='Where is the evidence?', capacity=1800, reader=None, current_model=None):
        return await (reader or self.reader).prepare([document(text)], question, current_model or model(),
            self.client, None, 'chat', capacity, CancellationToken())

    async def test_full_document_has_no_12000_token_gate(self):
        text = 'Evidence with exact constraint 4173.\n' * 3000
        rendered, stats = await self.prepare(text, capacity=count_tokens(text) + 2000)
        self.assertIn(text, rendered)
        self.assertEqual(stats[0]['mode'], 'full')
        self.client.create.assert_not_called()

    async def test_retrieval_reaches_middle_and_tail_without_claiming_full_read(self):
        text = ('irrelevant line\n' * 4000 + '\nZebraPin: 879421\n' + 'other line\n' * 4000 + '\nFalconPin: 763512')
        for question, expected in [('ZebraPin?', '879421'), ('FalconPin?', '763512')]:
            rendered, stats = await self.prepare(text, question)
            self.assertIn(expected, rendered)
            self.assertEqual(stats[0]['mode'], 'retrieval')
            self.assertLess(stats[0]['read_parts'], stats[0]['total_parts'])

    async def test_whole_document_task_visits_every_character_before_aggregation(self):
        text = 'Beginning evidence.\n' + 'ordinary paragraph\n' * 5000 + '\nFinal evidence.'
        rendered, stats = await self.prepare(text, 'Summarize all sections', capacity=1800)
        calls = self.client.create.await_args_list
        supplied = '\n'.join(str(call.args[0][-1].content) for call in calls)
        self.assertIn('Beginning evidence.', supplied)
        self.assertIn('Final evidence.', supplied)
        self.assertGreater(len(calls), 1)
        self.assertEqual(stats[0]['read_parts'], stats[0]['total_parts'])
        self.assertEqual(stats[0]['mode'], 'traversal')
        self.assertIn('非逐字原文', rendered)
        self.assertLess(count_tokens(rendered), 1800)
        self.assertEqual(''.join(chunk['text'] for chunk in split_text(text)), text)
        previous_calls = self.client.create.await_count
        await self.prepare(text, 'Summarize all sections', capacity=2400)
        self.assertEqual(self.client.create.await_count, previous_calls)

    async def test_short_files_lend_capacity_to_large_files(self):
        large = 'Evidence 4173\n' * 300
        rendered, stats = await self.reader.prepare([document('short'), document(large, id='large')],
            'Read the files', model(), self.client, None, 'chat', count_tokens(large) + 600)
        self.assertTrue(all(stat['mode'] == 'full' for stat in stats))
        self.assertIn(large, rendered)
        self.client.create.assert_not_called()

    async def test_partial_model_reading_is_not_reported_as_complete(self):
        self.client.create.side_effect = [reply(), reply('')]
        with self.assertRaises(EmptyModelResponse):
            await self.prepare('paragraph\n' * 10000, '总结全文')
        self.assertEqual(self.reader.summaries, {})

    async def test_missing_keyword_labels_distributed_excerpt(self):
        _, stats = await self.prepare('apples\n' * 12000, 'zebra')
        self.assertTrue(any('未找到直接匹配' in warning for warning in stats[0]['warnings']))

    async def test_semantic_retrieval_and_rerank_use_configured_services(self):
        text = 'ordinary context\n' * 2000 + '\nPayout evidence: 4173\n' + 'unrelated context\n' * 2000
        self.reader.embedding = {'dimension': 2}
        self.reader.rerank = {'model_name': 'fixture'}
        async def vectors(item, chunks, token):
            return [[1.0, 0.0] if 'Payout' in chunk['text'] else [0.0, 1.0] for chunk in chunks]
        async def rerank(query, documents, **kwargs):
            return {index: 1.0 if 'Payout' in text else 0.0 for index, text in enumerate(documents)}
        with patch.object(self.reader, '_vectors', side_effect=vectors), \
             patch('app.services.attachments.reading.encode_query', AsyncMock(return_value=[1.0, 0.0])), \
             patch('app.services.attachments.reading.rerank_documents', side_effect=rerank) as rank:
            rendered, stats = await self.prepare(text, 'How much compensation?')
        self.assertIn('4173', rendered)
        self.assertIn('向量', stats[0]['method'])
        self.assertIn('重排', stats[0]['method'])
        self.assertEqual(rank.call_count, 1)

    async def test_unavailable_embedding_falls_back_and_does_not_retry_each_phase(self):
        text = 'ordinary context\n' * 4000 + '\nPayout: 4173'
        self.reader.embedding = {'dimension': 2}
        with patch.object(self.reader, '_vectors', AsyncMock(side_effect=EmbeddingError('unavailable'))) as vectors:
            for _ in range(2):
                rendered, stats = await self.prepare(text, 'Payout?')
                self.assertIn('4173', rendered)
                self.assertTrue(any('关键词' in value for value in stats[0]['warnings']))
            self.assertEqual(vectors.await_count, 1)

    async def test_pdf_scan_uses_vision_and_text_only_reports_actionable_error(self):
        data = make_pdf(["70 70 230 230 re S"])
        item = document(extract_document('scan.pdf', data), 'scan.pdf', data)
        with self.assertRaisesRegex(FileReadingError, '支持图片'):
            await self.reader.prepare([item], 'Read', model(), self.client, None, 'chat', 3000)
        self.client.create.return_value = reply('Visual transcription 4173')
        rendered, stats = await self.reader.prepare([item], 'Read', model(True), self.client, None, 'chat', 3000)
        self.assertIn('Visual transcription 4173', rendered)
        self.assertTrue(stats[0]['warnings'])
        self.assertIsInstance(self.client.create.await_args.args[0][-1].content[-1], Image)

    async def test_remote_index_cancellation_aborts_in_flight_request(self):
        token, started = CancellationToken(), asyncio.Event()
        async def pending():
            started.set()
            await asyncio.Event().wait()
        task = asyncio.create_task(self.reader._remote(pending(), token))
        await started.wait()
        token.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)


class IndexTests(unittest.IsolatedAsyncioTestCase):
    async def test_upgrade_preserves_old_budget_and_later_unlimited_choice(self):
        from app.core.attachment_schema import upgrade_attachment_reading
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        try:
            async with engine.begin() as connection:
                await connection.exec_driver_sql('CREATE TABLE budget_settings (id TEXT PRIMARY KEY, max_total_tokens INTEGER)')
                await connection.exec_driver_sql("INSERT INTO budget_settings VALUES ('default', 12345)")
                await upgrade_attachment_reading(connection)
                row = (await connection.exec_driver_sql('SELECT * FROM budget_settings')).one()
                self.assertEqual(tuple(row), ('default', 12345, 1))
                await connection.exec_driver_sql('UPDATE budget_settings SET enforce_limits=0')
                await upgrade_attachment_reading(connection)
                row = (await connection.exec_driver_sql('SELECT * FROM budget_settings')).one()
                self.assertEqual(tuple(row), ('default', 12345, 0))
        finally:
            await engine.dispose()

    async def test_index_cache_tracks_transcribed_content_and_cascades_on_delete(self):
        from sqlalchemy import event
        with tempfile.TemporaryDirectory() as folder:
            engine = create_async_engine('sqlite+aiosqlite:///' + Path(folder, 'index.db').as_posix())
            @event.listens_for(engine.sync_engine, 'connect')
            def foreign_keys(connection, _):
                connection.execute('PRAGMA foreign_keys=ON')
            try:
                async with engine.begin() as connection:
                    await connection.run_sync(Base.metadata.create_all)
                factory = async_sessionmaker(engine, expire_on_commit=False)
                async with factory() as db:
                    item = ChatAttachment(id='file', filename='notes.txt', kind='document', size=5,
                                          mime_type='text/plain', data=b'notes', text='old text')
                    db.add(item)
                    await db.commit()
                reader = AttachmentReader(factory)
                reader.loaded, reader.identity, reader.embedding = True, 'fixture', {'dimension': 2}
                async def encode(texts, **kwargs):
                    return [[1.0, 0.0] for _ in texts]
                with patch('app.services.attachments.reading.encode_texts', side_effect=encode) as mock:
                    await reader._vectors(item, split_text('first transcription'), None)
                    await reader._vectors(item, split_text('first transcription'), None)
                    self.assertEqual(mock.call_count, 1)
                    await reader._vectors(item, split_text('changed transcription'), None)
                    self.assertEqual(mock.call_count, 2)
                async with factory() as db:
                    self.assertIsNotNone(await db.get(AttachmentIndex, item.id))
                    await db.delete(await db.get(ChatAttachment, item.id))
                    await db.commit()
                    self.assertIsNone(await db.get(AttachmentIndex, item.id))
            finally:
                await engine.dispose()
