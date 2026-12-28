"""文档切分接口。文本输入与分段输出均有独立上限。"""
import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.models.chunk import TokenChunkerConfig
from app.services.chunking.splitter import (
    ChunkLimitError, DEFAULT_DELIMITERS, MAX_CHUNK_TOKENS, MAX_DELIMITER_CHARS, MAX_TEXT_CHARS,
)

router = APIRouter(prefix="/api/chunk", tags=["chunk"])


class ChunkRequest(BaseModel):
    text: str = Field(json_schema_extra={"maxLength": MAX_TEXT_CHARS})
    chunk_token_num: int = Field(default=512, ge=1, le=MAX_CHUNK_TOKENS)
    delimiter: str = Field(default=DEFAULT_DELIMITERS, json_schema_extra={"maxLength": MAX_DELIMITER_CHARS})
    overlapped_percent: float = Field(default=0.0, json_schema_extra={"minimum": 0, "exclusiveMaximum": 100})


class ChunkResponse(BaseModel):
    chunks: list[str]
    count: int


def _split(req: ChunkRequest, mode: Literal["merge", "title", "token"]) -> ChunkResponse:
    # 超限时不在校验错误中回显整篇文档。
    if len(req.text) > MAX_TEXT_CHARS:
        raise HTTPException(413, "内容超过 100 万字符，请分批处理")
    if not req.text.strip():
        raise HTTPException(400, "请输入文本")

    from app.services.chunking.naive_merge import naive_merge
    from app.services.chunking.title_chunker import TitleChunker
    from app.services.chunking.token_chunker import TokenChunker

    config = TokenChunkerConfig(
        chunk_token_size=req.chunk_token_num,
        delimiters=[req.delimiter],
        overlapped_percent=req.overlapped_percent,
    )
    try:
        if mode == "title":
            chunks = TitleChunker(config).chunk_text(req.text, delimiter=req.delimiter)
        elif mode == "merge":
            chunks = naive_merge(req.text, req.chunk_token_num, req.delimiter, req.overlapped_percent)
        else:
            chunks = [item["text"] for item in TokenChunker(config).chunk("text", req.text)]
    except ChunkLimitError as error:
        raise HTTPException(422, str(error)) from None
    return ChunkResponse(chunks=chunks, count=len(chunks))


@router.post("/naive-merge", response_model=ChunkResponse)
async def naive_merge_chunks(req: ChunkRequest):
    return await asyncio.to_thread(_split, req, "merge")


@router.post("/title-chunk", response_model=ChunkResponse)
async def title_chunk(req: ChunkRequest):
    return await asyncio.to_thread(_split, req, "title")


@router.post("/token-chunk", response_model=ChunkResponse)
async def token_chunk(req: ChunkRequest):
    return await asyncio.to_thread(_split, req, "token")
