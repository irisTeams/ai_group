"""Inspect PDF structure locally before spending tokens on page images."""
from collections import Counter

from app.services.parser.parsers import DocumentParseError


POLICY_VERSION = 'pdf-layout-v3'


def inspect_pdf(data: bytes) -> list[dict]:
    from app.services.parser.pdf import open_pdf
    from app.services.attachments.pdf_graphics import page_layout

    with open_pdf(data) as document:
        if document.page_count > 10000:
            raise DocumentParseError("PDF 页数超过解析资源容量，请拆分后上传")
        result = []
        repeated = Counter()
        text_size = 0
        for number in range(1, document.page_count + 1):
            with document.page(number) as page:
                item = page_layout(page, number)
            text_size += len(item["text"])
            if text_size > 32 * 1024 * 1024:
                raise DocumentParseError("文件展开后的正文超过解析资源容量，请拆分后上传；原文件未被截断")
            repeated.update(item["small_images"])
            result.append(item)
    for item in result:
        item["visual"] |= any(repeated[key] == 1 for key in item.pop("small_images"))
        item["reason"] = "扫描页面" if item["required"] else "图片或图表" if item["visual"] else "文字与表格"
    return result


def page_text(page: dict) -> str:
    text = page['text']
    if page['required']:
        text += '\n[需视觉识别：本页包含无法从文字层读取的内容]'
    elif page['visual']:
        text += '\n[本页含图片或图表，可按需补充识别]'
    elif page['blank']:
        text = '[空白页]'
    return text


def pdf_text(pages: list[dict]) -> str:
    return '\n\n'.join(f'〔第 {page["number"]} 页〕\n{page_text(page)}' for page in pages)
