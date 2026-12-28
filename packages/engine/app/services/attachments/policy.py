"""Local chat attachment limits, independent from provider and knowledge-library limits."""
from pathlib import Path
from collections.abc import Sequence
from fastapi import HTTPException
from app.models.attachments import ChatAttachment
from app.models.orm import ModelConfig
from app.services.discussion.context import count_tokens
from app.services.models.input_policy import validate_attachment_images
from app.services.attachments.extractors import DOCUMENT_EXTENSIONS, TEXT_EXTENSIONS

MIB = 1024 * 1024
MAX_FILES = 6
MAX_FILE_BYTES = 20 * MIB
MAX_TOTAL_BYTES = MAX_FILES * MAX_FILE_BYTES
MAX_IMAGE_PIXELS = 50_000_000
MIN_DOCUMENT_TOKENS = 512
IMAGE_TOKENS = 4096
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def attachment_capabilities() -> dict:
    documents = sorted(DOCUMENT_EXTENSIONS)
    groups = [
        {"id": "image", "label": "图片", "extensions": sorted(IMAGE_EXTENSIONS), "max_bytes": MAX_FILE_BYTES},
        {"id": "document", "label": "文档", "extensions": documents, "max_bytes": 20 * MIB},
        {"id": "text", "label": "文本、代码与数据", "extensions": sorted(TEXT_EXTENSIONS), "max_bytes": MAX_FILE_BYTES},
    ]
    return {"groups": groups, "extensions": [ext for group in groups for ext in group["extensions"]],
            "max_files": MAX_FILES, "max_total_bytes": MAX_TOTAL_BYTES,
            "max_text_tokens": None, "max_total_tokens": None,
            "max_pdf_pages": None, "max_image_pixels": MAX_IMAGE_PIXELS,
            "image_max_edge": 1600, "animated_images": False, "ocr": False}


def file_limit(filename: str) -> int:
    suffix = Path(filename).suffix.lower()
    for group in attachment_capabilities()["groups"]:
        if suffix in group["extensions"]:
            return group["max_bytes"]
    hints = {".doc": "旧版 DOC 请另存为 DOCX", ".ppt": "旧版 PPT 请另存为 PPTX 或 PDF",
             ".zip": "请解压后选择需要分析的文件"}
    raise HTTPException(400, hints.get(suffix, "暂不支持此格式，请转换为 PDF、Office 文档、文本或图片"))


def estimate_tokens(item: ChatAttachment) -> int:
    return IMAGE_TOKENS if item.kind == "image" else count_tokens(item.text)


def validate_message_files(items: Sequence[ChatAttachment], models: Sequence[ModelConfig], budget: dict) -> None:
    if not items:
        return
    validate_attachment_images(items, models)
    if sum(item.size for item in items) > MAX_TOTAL_BYTES:
        raise HTTPException(413, "每条消息最多 6 个附件，每个文件不能超过 20 MB")
    if any(item.size > MAX_FILE_BYTES for item in items):
        raise HTTPException(413, "每个文件不能超过 20 MB")
