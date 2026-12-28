"""PDFium lifetime and threading shared by indexing, attachment analysis and vision."""
from contextlib import closing, contextmanager
from ctypes import c_ushort
from codecs import decode
import threading

import pypdfium2 as pdfium
import pypdfium2.raw as pdf
from PIL import Image

from app.services.parser.parsers import DocumentParseError


# PDFium forbids concurrent native calls even for unrelated documents. Let
# uploads and vision requests take turns at page boundaries on worker threads.
_native = threading.Lock()


class PdfReader:
    def __init__(self, document: pdfium.PdfDocument):
        self._document = document
        self.page_count = len(document)
        self._buffer = (c_ushort * 4096)()

    @property
    def title(self) -> str:
        with _native:
            return self._document.get_metadata_value("Title")

    @contextmanager
    def page(self, number: int):
        with _native, closing(self._document[number - 1]) as page:
            yield page

    def text(self, number: int) -> str:
        # For indexing, use only the text layer and release it before the page.
        with _native:
            page = pdf.FPDF_LoadPage(self._document, number - 1)
            if not page:
                raise pdfium.PdfiumError("Cannot read page")
            try:
                box = pdf.FS_RECTF()
                if not pdf.FPDF_GetPageBoundingBox(page, box):
                    raise pdfium.PdfiumError("Cannot read page bounds")
                layer = pdf.FPDFText_LoadPage(page)
                if not layer:
                    raise pdfium.PdfiumError("Cannot read text layer")
                try:
                    return self._unicode_text(layer, box)
                finally:
                    pdf.FPDFText_ClosePage(layer)
            finally:
                pdf.FPDF_ClosePage(page)

    def _unicode_text(self, layer, box) -> str:
        # BoundedText keeps non-BMP characters and honors the page crop box.
        # If the reusable buffer filled up, query the required UTF-16 length
        # and retry with space for the terminator rather than clipping a page.
        args = (layer, box.left, box.top, box.right, box.bottom)
        get_text = pdf.FPDFText_GetBoundedText
        size = get_text(*args, self._buffer, len(self._buffer))
        if size == len(self._buffer):
            required = get_text(*args, None, 0)
            self._buffer = (c_ushort * (required + 2))()
            size = get_text(*args, self._buffer, len(self._buffer))
        if size < 0 or size >= len(self._buffer):
            raise pdfium.PdfiumError("Incomplete text layer")
        text = decode(memoryview(self._buffer)[:size], "utf-16-le", errors="replace")
        return text.removesuffix("\x00").replace("\r\n", "\n")


@contextmanager
def open_pdf(data: bytes):
    try:
        with _native:
            document = pdfium.PdfDocument(data)
        try:
            with _native:
                reader = PdfReader(document)
            yield reader
        finally:
            with _native:
                document.close()
    except pdfium.PdfiumError as exc:
        if exc.err_code in (pdf.FPDF_ERR_PASSWORD, pdf.FPDF_ERR_SECURITY):
            raise DocumentParseError("PDF 已加密，请先解密后上传") from None
        raise DocumentParseError("PDF 无法读取，文件可能损坏，请重新导出后重试") from None


def render_page(data: bytes, number: int) -> Image.Image:
    with open_pdf(data) as doc, doc.page(number) as page:
        scale = min(2, 1600 / max(page.get_size()))
        with closing(page.render(scale=scale, rev_byteorder=True)) as bitmap:
            # Detach the image before releasing the PDFium bitmap. No PNG round trip.
            return bitmap.to_pil().convert("RGB")
