"""Bounded parser preview; does not index or claim persistence."""
import asyncio
from fastapi import APIRouter, File, HTTPException, UploadFile
from app.services.documents.ingestion import parse_bytes, read_upload
from app.services.parser.parsers import DocumentParseError

router = APIRouter(prefix="/api/documents", tags=["documents"])


@router.post("/parse")
async def parse_document(file: UploadFile = File(...)):
    filename, content = await read_upload(file)
    try:
        result = await asyncio.to_thread(parse_bytes, filename, content)
    except DocumentParseError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"filename": filename, "file_size": f"{len(content) / 1024:.1f} KB",
            "sections_count": len(result["sections"]), "has_images": bool(result.get("images")),
            "has_tables": bool(result.get("metadata", {}).get("tables_count")), "metadata": result.get("metadata", {}),
            "page_count": result.get("page_count"), "preview": result["sections"][0][0][:2000]}
