"""Bounded text extraction with source locations; OCR and legacy .doc are explicit gaps."""
import html
import re
from abc import ABC, abstractmethod
from pathlib import Path
from zipfile import ZipFile

MAX_PAGES = 1000
MAX_TEXT_CHARS = 2_000_000


class DocumentParseError(ValueError):
    pass


class BaseParser(ABC):
    @abstractmethod
    def parse(self, file_path: str) -> dict:
        ...


def read_text(path):
    data = Path(path).read_bytes()
    if b"\x00" in data:
        raise DocumentParseError("文本包含二进制内容，请转换为 UTF-8 文本后重试")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = data.decode(encoding)
            if len(text) > MAX_TEXT_CHARS:
                raise DocumentParseError("文档文字超过 200 万字符，请拆分后上传")
            return text
        except UnicodeDecodeError:
            pass
    raise DocumentParseError("无法识别文本编码，请转换为 UTF-8 后重试")


def result(sections, **extra):
    if not any(text.strip() for text, _ in sections):
        raise DocumentParseError("文档没有可提取的文字；扫描 PDF 请先进行 OCR")
    if sum(len(text) for text, _ in sections) > MAX_TEXT_CHARS:
        raise DocumentParseError("文档文字超过 200 万字符，请拆分后上传")
    return {"sections": sections, "images": None, "tables": None, "metadata": {}, **extra}


class TextParser(BaseParser):
    def parse(self, file_path):
        return result([(read_text(file_path), "正文")])


class MarkdownParser(BaseParser):
    def parse(self, file_path):
        sections = []
        for block in re.split(r"(?=^#{1,6}\s)", read_text(file_path), flags=re.M):
            if block.strip():
                match = re.match(r"^#{1,6}\s+(.+)", block)
                sections.append((block, match.group(1) if match else "正文"))
        return result(sections)


class HTMLParser(BaseParser):
    def parse(self, file_path):
        text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", read_text(file_path), flags=re.S | re.I)
        text = html.unescape(re.sub(r"<[^>]+>", "\n", text))
        return result([(text, "正文")])


class PDFParser(BaseParser):
    def parse(self, file_path):
        try:
            data = Path(file_path).read_bytes()
        except OSError:
            raise DocumentParseError("PDF 无法读取，请检查文件路径和权限") from None
        return self.parse_data(data)

    def parse_data(self, data: bytes):
        try:
            from app.services.parser.pdf import open_pdf
        except ImportError:
            raise DocumentParseError("PDF 解析未安装，请安装 pypdfium2 后重试") from None
        try:
            with open_pdf(data) as doc:
                page_count = doc.page_count
                if page_count > MAX_PAGES:
                    raise DocumentParseError("PDF 超过 1000 页，请拆分后上传")
                sections, blank_pages, char_count = [], [], 0
                for number in range(1, page_count + 1):
                    text = doc.text(number)
                    char_count += len(text)
                    if char_count > MAX_TEXT_CHARS:
                        raise DocumentParseError("文档文字超过 200 万字符，请拆分后上传")
                    if text.strip():
                        sections.append((text, f"page_{number}"))
                    else:
                        blank_pages.append(number)
                metadata = {"title": doc.title, "blank_pages": blank_pages}
                return result(sections, metadata=metadata, page_count=page_count)
        except DocumentParseError:
            raise
        except Exception:
            raise DocumentParseError("PDF 无法读取，文件可能损坏，请重新导出后重试") from None


class DOCXParser(BaseParser):
    def parse(self, file_path):
        try:
            from docx import Document
            from docx.table import Table
            from docx.text.paragraph import Paragraph
        except ImportError:
            raise DocumentParseError("DOCX 解析未安装，请安装 python-docx 后重试") from None
        try:
            with ZipFile(file_path) as archive:
                if sum(item.file_size for item in archive.infolist()) > 50 * 1024 * 1024:
                    raise DocumentParseError("DOCX 解压内容超过 50 MB，请拆分后上传")
            doc = Document(file_path)
            sections, chapter, paragraph, table_number = [], "正文", 0, 0
            for element in doc.element.body.iterchildren():
                tag = element.tag.rsplit("}", 1)[-1]
                if tag == "p":
                    para = Paragraph(element, doc)
                    paragraph += 1
                    if para.style and para.style.name.lower().startswith("heading"):
                        chapter = para.text
                    if para.text.strip():
                        sections.append((para.text, f"{chapter} · 段落 {paragraph}"))
                elif tag == "tbl":
                    table_number += 1
                    table = Table(element, doc)
                    text = "\n".join(" | ".join(cell.text.replace("\n", " / ") for cell in row.cells) for row in table.rows)
                    if text.strip():
                        sections.append((text, f"{chapter} · 表格 {table_number}"))
            return result(sections, metadata={"tables_count": table_number})
        except DocumentParseError:
            raise
        except Exception:
            raise DocumentParseError("DOCX 无法读取，文件可能损坏，请重新保存后重试") from None


def get_parser(file_path: str, file_type: str = "") -> BaseParser:
    ext = Path(file_path).suffix.lower().lstrip(".") or file_type.lower()
    parsers = {"txt": TextParser, "md": MarkdownParser, "markdown": MarkdownParser,
               "html": HTMLParser, "htm": HTMLParser, "pdf": PDFParser, "docx": DOCXParser}
    if ext == "doc":
        raise DocumentParseError("暂不支持旧版 .doc，请另存为 .docx 后上传")
    if ext not in parsers:
        raise DocumentParseError("不支持此文件格式")
    return parsers[ext]()
