"""Full PDF lifetimes shared by knowledge indexing and chat workers."""
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

import pypdfium2 as pdfium

from app.services.attachments.pdf_layout import inspect_pdf
from app.services.discussion.context import count_uncached_tokens
from app.services.documents.ingestion import make_chunks, parse_bytes
from app.services.parser.parsers import DocumentParseError
from app.services.parser.pdf import render_page
from tests.pdf_fixture import image_at, make_pdf, text_at


class PdfEngineTests(unittest.TestCase):
    def test_chinese_body_is_searchable_at_its_original_page_and_renders(self):
        text = "预算上限五千元，资料费另计。\n第二轮决策依据，费用为4173元。"
        data = make_pdf([text_at("Overview"), text_at(text)])
        parsed = parse_bytes("课程计划.pdf", data)
        self.assertEqual(parsed["sections"][1], (text, "page_2"))
        chunks = make_chunks(parsed, "doc", "kb", 1, 512)
        self.assertEqual(chunks[1]["content_with_weight"], text)
        self.assertEqual(chunks[1]["position_info"]["page"], 2)
        page = inspect_pdf(data)[1]
        self.assertEqual(page["text"], text)
        self.assertFalse(page["visual"])
        with render_page(data, 2) as image:
            self.assertLess(image.convert("L").getextrema()[0], 200)

    def test_whole_page_token_count_is_reused_and_long_pages_still_split(self):
        parsed = parse_bytes("short.pdf", make_pdf([text_at("Short page"), text_at("Another page")]))
        with patch("app.services.documents.ingestion.count_uncached_tokens", wraps=count_uncached_tokens) as count:
            chunks = make_chunks(parsed, "doc", "kb", 1, 512)
            self.assertEqual(count.call_count, 2)
        self.assertEqual([chunk["position_info"]["page"] for chunk in chunks], [1, 2])
        for chunk in chunks:
            self.assertEqual(chunk["token_count"], count_uncached_tokens(chunk["content_with_weight"]))

        text = "Reading books takes time.\n" * 40 + "Last line"
        dense = parse_bytes("dense.pdf", make_pdf([text_at(text)]))
        pieces = make_chunks(dense, "doc", "kb", 1, 32)
        self.assertGreater(len(pieces), 1)
        self.assertEqual("".join(p["content_with_weight"] for p in pieces), text)
        self.assertTrue(all(p["token_count"] <= 32 for p in pieces))

    def test_long_page_then_blank_then_short_preserves_boundaries_and_unicode_title(self):
        text = ("book " * 16 + "chapter\n") * 50 + "final marker"
        data = make_pdf([text_at(text), "", text_at("short")], title="方案复核")
        result = parse_bytes("report.PDF", data)
        self.assertEqual(result["metadata"], {"title": "方案复核", "blank_pages": [2]})
        self.assertEqual(result["sections"], [(text, "page_1"), ("short", "page_3")])
        self.assertEqual(inspect_pdf(data)[0]["text"], text)

    def test_content_order_curves_small_illustrations_and_blank_pages(self):
        header = text_at("Footer", 50, 100) + text_at("Title", 50, 790)
        data = make_pdf([header, header + "40 200 m 100 100 300 80 400 200 c S",
                         header + image_at(50, 200, 100, 100), ""])
        layout = inspect_pdf(data)
        self.assertEqual(layout[0]["text"], "Title\nFooter")
        self.assertEqual([page["visual"] for page in layout], [False, True, True, False])
        self.assertTrue(layout[3]["blank"])

    def test_invalid_and_password_protected_documents_have_distinct_errors(self):
        with self.assertRaisesRegex(DocumentParseError, "PDF 无法读取"):
            inspect_pdf(b"not a PDF")
        error = pdfium.PdfiumError("password", err_code=pdfium.raw.FPDF_ERR_PASSWORD)
        with patch.object(pdfium, "PdfDocument", side_effect=error):
            with self.assertRaisesRegex(DocumentParseError, "PDF 已加密"):
                parse_bytes("locked.pdf", b"%PDF")
            with self.assertRaisesRegex(DocumentParseError, "PDF 已加密"):
                inspect_pdf(b"%PDF")

    def test_parallel_upload_layout_and_rotated_render_do_not_share_page_data(self):
        def read(index):
            label = f"Document {index}"
            data = make_pdf([text_at(label), image_at(0, 0, 595, 842)], rotation=90)
            self.assertEqual(parse_bytes("mixed.pdf", data)["sections"], [(label, "page_1")])
            layout = inspect_pdf(data)
            self.assertEqual(layout[0]["text"], label)
            self.assertTrue(layout[1]["required"])
            with render_page(data, 2) as image:
                self.assertEqual(image.width, 1600)
                self.assertLess(image.height, image.width)
                self.assertEqual(image.getpixel((800, 500)), (52, 106, 180))

        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(read, range(8)))
