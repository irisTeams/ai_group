"""Book-sized text PDFs retain distant evidence; default parser limits persist failures."""
import unittest

from tests import test_documents as fixtures
from tests.pdf_fixture import make_pdf, text_at


class BookDocumentTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.DocumentIntegrationTests.asyncSetUp
    asyncTearDown = fixtures.DocumentIntegrationTests.asyncTearDown
    upload = fixtures.DocumentIntegrationTests.upload
    documents = fixtures.DocumentIntegrationTests.documents
    search = fixtures.DocumentIntegrationTests.search

    async def test_256_page_book_keeps_middle_and_final_evidence_after_reopen(self):
        pages = []
        for number in range(1, 257):
            text = f'Chapter {number}\n' + 'Reference exercises preserve recorded progress.\n' * 18
            if number == 128:
                text += 'middleproofmarker budget 4173\n'
            elif number == 256:
                text += 'finalproofmarker reserve 8629\n'
            pages.append(text_at(text))
        content = make_pdf(pages)
        doc_id = await self.upload(content, 'synthetic-book.pdf')
        record = (await self.documents())[0]
        self.assertEqual(record['stage'], 'ready')
        self.assertEqual(record['metadata']['page_count'], 256)
        self.assertGreaterEqual(record['chunk_count'], 256)
        await self.engine.dispose()
        for marker, number, fact in (('middleproofmarker', 128, '4173'), ('finalproofmarker', 256, '8629')):
            found = (await self.search(question=marker)).json()
            self.assertGreater(found['total'], 0)
            first = found['chunks'][0]
            self.assertEqual(first['doc_id'], doc_id)
            self.assertEqual(first['position']['page'], number)
            self.assertIn(fact, first['content_with_weight'])

    async def test_default_page_and_text_limits_fail_without_partial_index(self):
        oversized_pdf = make_pdf([""] * 1001)
        for content, name, expected in ((oversized_pdf, 'too-many-pages.pdf', '1000 页'),
                                         (b'x' * 2_000_001, 'too-many-characters.txt', '200 万字符')):
            doc_id = await self.upload(content, name)
            record = next(item for item in await self.documents() if item['id'] == doc_id)
            self.assertEqual(record['stage'], 'failed')
            self.assertIn(expected, record['error'])
            self.assertEqual(record['chunk_count'], 0)
            preview = await self.client.get(f'/api/knowledge/bases/kb-a/documents/{doc_id}/chunks')
            self.assertEqual(preview.json()['items'], [])
