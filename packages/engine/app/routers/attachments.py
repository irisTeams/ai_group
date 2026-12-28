import asyncio
from urllib.parse import quote
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.models.attachments import ChatAttachment
from app.repositories.attachments import describe, resolve
from app.services.attachments.parser import parse_attachment
from app.services.attachments.policy import attachment_capabilities, file_limit

router = APIRouter(prefix="/api/attachments", tags=["attachments"])


@router.get("/capabilities")
async def upload_capabilities():
    return attachment_capabilities()


@router.post("", status_code=201)
async def upload(file: UploadFile = File(...), db: AsyncSession = Depends(get_db)):
    filename = (file.filename or "attachment").replace("\\", "/").rsplit("/", 1)[-1][:400]
    content = bytearray()
    try:
        limit = file_limit(filename)
        while part := await file.read(65536):
            content.extend(part)
            if len(content) > limit:
                raise HTTPException(413, f"此类型单个文件不能超过 {limit // 1024 // 1024} MB")
    finally:
        await file.close()
    if not content:
        raise HTTPException(400, "不能上传空文件")
    kind, mime, data, text = await asyncio.to_thread(parse_attachment, filename, bytes(content))
    item = ChatAttachment(filename=filename, kind=kind, mime_type=mime, size=len(content), data=data, text=text)
    db.add(item)
    await db.flush()
    return describe(item)


@router.get("/{attachment_id}")
async def preview(attachment_id: str, offset: int = Query(default=0, ge=0), limit: int = Query(default=30000, ge=1000, le=100000), db: AsyncSession = Depends(get_db)):
    item = (await resolve(db, [attachment_id]))[0]
    end = min(len(item.text), offset + limit)
    return {**describe(item), "text": item.text[offset:end], 'total_chars': len(item.text),
            'next_offset': end if end < len(item.text) else None}


@router.get("/{attachment_id}/content")
async def content(attachment_id: str, download: bool = False, db: AsyncSession = Depends(get_db)):
    item = (await resolve(db, [attachment_id]))[0]
    disposition = "attachment" if download or item.kind != "image" else "inline"
    return Response(item.data, media_type=item.mime_type, headers={
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(item.filename, safe='')}",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
    })


@router.delete("/{attachment_id}", status_code=204)
async def remove(attachment_id: str, db: AsyncSession = Depends(get_db)):
    item = (await resolve(db, [attachment_id], unbound=True))[0]
    await db.delete(item)
