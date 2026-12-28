"""Local, non-executing file extraction with source locations and resource guards."""
import csv
import io
from html.parser import HTMLParser
from pathlib import Path
from zipfile import ZipFile

from app.services.parser.parsers import DocumentParseError

MAX_EXTRACTED_CHARS = 32 * 1024 * 1024
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
csv.field_size_limit(MAX_EXTRACTED_CHARS)
DOCUMENT_EXTENSIONS = {'.pdf', '.docx', '.xlsx', '.xls', '.pptx', '.odt', '.rtf', '.epub'}
TEXT_EXTENSIONS = {
    '.txt', '.md', '.markdown', '.html', '.htm', '.csv', '.tsv', '.json', '.jsonl', '.yaml', '.yml',
    '.xml', '.log', '.sql', '.py', '.js', '.jsx', '.ts', '.tsx', '.vue', '.css', '.scss', '.java',
    '.c', '.h', '.cpp', '.hpp', '.cs', '.go', '.rs', '.rb', '.php', '.swift', '.kt', '.sh', '.ps1',
    '.toml', '.ini', '.cfg', '.tex', '.srt', '.vtt',
}


class TextHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style'}:
            self.hidden += 1
        elif tag in {'p', 'div', 'br', 'tr', 'li', 'h1', 'h2', 'h3'}:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in {'script', 'style'}:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def html_text(text):
    parser = TextHTML()
    parser.feed(text)
    return ''.join(parser.parts)


def decode_text(data):
    encodings = ['utf-16'] if data.startswith((b'\xff\xfe', b'\xfe\xff')) else ['utf-8-sig', 'gb18030']
    for encoding in encodings:
        try:
            text = data.decode(encoding)
            if '\x00' in text:
                break
            return text
        except UnicodeError:
            continue
    raise DocumentParseError('无法识别文本编码或文件包含二进制数据，请另存为 UTF-8 后上传')


def check_archive(data):
    with ZipFile(io.BytesIO(data)) as archive:
        if len(archive.infolist()) > 20000 or sum(item.file_size for item in archive.infolist()) > MAX_ARCHIVE_BYTES:
            raise DocumentParseError('文件解压后的内容过大，超过解析资源容量，请拆分后上传')
        if any(item.flag_bits & 1 for item in archive.infolist()):
            raise DocumentParseError('文件已加密，请先解密后上传')


def extract_document(filename, data):
    suffix = Path(filename).suffix.lower()
    sections, size = [], 0

    def add(label, text):
        nonlocal size
        if not text.strip():
            return
        size += len(label) + len(text) + 8
        if size > MAX_EXTRACTED_CHARS:
            raise DocumentParseError('文件展开后的正文超过解析资源容量，请拆分后上传；原文件未被截断')
        sections.append(f'〔{label}〕\n{text}')

    try:
        if suffix in TEXT_EXTENSIONS:
            text = decode_text(data)
            if suffix in {'.html', '.htm'}:
                text = html_text(text)
            if suffix in {'.csv', '.tsv'}:
                reader = csv.reader(io.StringIO(text), delimiter='\t' if suffix == '.tsv' else ',')
                for number, row in enumerate(reader, 1):
                    add(f'行 {number}', ' | '.join(row))
            else:
                # Line numbering also makes source code and logs attributable.
                for start in range(0, len(text), 12000):
                    add(f'字符 {start + 1}–{min(len(text), start + 12000)}', text[start:start + 12000])
        elif suffix == '.pdf':
            from app.services.attachments.pdf_layout import inspect_pdf, page_text
            for page in inspect_pdf(data):
                add(f'第 {page["number"]} 页', page_text(page))
        elif suffix == '.docx':
            check_archive(data)
            from docx import Document
            from docx.table import Table
            from docx.text.paragraph import Paragraph
            document = Document(io.BytesIO(data))
            for number, element in enumerate(document.element.body.iterchildren(), 1):
                tag = element.tag.rsplit('}', 1)[-1]
                if tag == 'p':
                    add(f'段落 {number}', Paragraph(element, document).text)
                elif tag == 'tbl':
                    table = Table(element, document)
                    add(f'表格 {number}', '\n'.join(' | '.join(cell.text for cell in row.cells) for row in table.rows))
            if document.inline_shapes:
                add('图片说明', '文档包含嵌入图片，当前正文未识别图片内容；需要图表分析时请另存为 PDF。')
        elif suffix == '.xlsx':
            check_archive(data)
            from openpyxl import load_workbook
            workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
            try:
                for sheet in workbook:
                    sheet.reset_dimensions()
                    for number, row in enumerate(sheet.iter_rows(values_only=False), 1):
                        values = [f'{cell.column_letter}: {cell.value}' for cell in row if cell.value is not None]
                        add(f'工作表 {sheet.title} · 行 {number}', ' | '.join(values))
                add('电子表格说明', '保留原始单元格值与公式，不执行公式、宏或外部链接。金额合计等计算须核对全部相关行。')
            finally:
                workbook.close()
        elif suffix == '.xls':
            import xlrd
            workbook = xlrd.open_workbook(file_contents=data, on_demand=True)
            try:
                for sheet in workbook.sheets():
                    for row in range(sheet.nrows):
                        values = []
                        for col in range(sheet.ncols):
                            cell = sheet.cell(row, col)
                            value = xlrd.xldate_as_datetime(cell.value, workbook.datemode).isoformat() if cell.ctype == xlrd.XL_CELL_DATE else cell.value
                            if value != '':
                                values.append(f'列 {col + 1}: {value}')
                        add(f'工作表 {sheet.name} · 行 {row + 1}', ' | '.join(values))
            finally:
                workbook.release_resources()
        elif suffix == '.pptx':
            check_archive(data)
            from pptx import Presentation
            presentation = Presentation(io.BytesIO(data))

            def shape_text(shape):
                if hasattr(shape, 'shapes'):
                    return '\n'.join(shape_text(child) for child in shape.shapes)
                if shape.has_table:
                    return '\n'.join(' | '.join(cell.text for cell in row.cells) for row in shape.table.rows)
                if shape.has_text_frame:
                    return shape.text
                return '[非文字对象；分析图表请另存为 PDF]'

            for number, slide in enumerate(presentation.slides, 1):
                text = '\n'.join(shape_text(shape) for shape in slide.shapes)
                if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                    text += '\n演讲备注：' + slide.notes_slide.notes_text_frame.text
                add(f'幻灯片 {number}', text)
        elif suffix in {'.odt', '.epub'}:
            check_archive(data)
            from defusedxml import ElementTree
            with ZipFile(io.BytesIO(data)) as archive:
                if suffix == '.odt':
                    root = ElementTree.fromstring(archive.read('content.xml'))
                    for number, element in enumerate(root.iter(), 1):
                        if element.tag.rsplit('}', 1)[-1] in {'p', 'h'}:
                            add(f'段落 {number}', ''.join(element.itertext()))
                else:
                    container = ElementTree.fromstring(archive.read('META-INF/container.xml'))
                    opf = next(element.attrib['full-path'] for element in container.iter() if element.tag.endswith('rootfile'))
                    root = ElementTree.fromstring(archive.read(opf))
                    manifest = {e.attrib['id']: e.attrib['href'] for e in root.iter() if e.tag.endswith('}item')}
                    from posixpath import dirname, join, normpath
                    from urllib.parse import unquote
                    for number, element in enumerate((e for e in root.iter() if e.tag.endswith('}itemref')), 1):
                        name = normpath(join(dirname(opf), unquote(manifest[element.attrib['idref']].split('#')[0])))
                        add(f'章节 {number}', html_text(decode_text(archive.read(name))))
        elif suffix == '.rtf':
            from striprtf.striprtf import rtf_to_text
            add('正文', rtf_to_text(decode_text(data)))
        else:
            raise DocumentParseError('此格式暂不支持')
    except DocumentParseError:
        raise
    except ImportError:
        raise DocumentParseError('当前环境缺少此格式的解析组件，请更新应用后重试') from None
    except Exception:
        raise DocumentParseError('文件无法解析，可能已加密、损坏或格式不符，请重新导出后上传') from None
    if not sections:
        raise DocumentParseError('文件没有可读取的内容')
    return '\n\n'.join(sections)
