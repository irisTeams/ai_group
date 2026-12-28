"""Search only explicitly selected, enabled knowledge collections."""
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.models.retrieval import SearchRequest, SearchResponse
from app.services.documents.retrieval import load_retrieval_inputs, rank_retrieval_inputs

router = APIRouter(prefix="/api/search", tags=["search"])


@router.post("/", response_model=SearchResponse)
async def search_chunks(req: SearchRequest, db: AsyncSession = Depends(get_db)):
    inputs = await load_retrieval_inputs(db, req.question, req.kb_ids, project_id=req.project_id,
        doc_ids=req.doc_ids, vector_weight=req.vector_similarity_weight)
    # The independent validation endpoint is read-only. Release its pooled
    # connection before vector/rerank HTTP calls, just as the chat worker does.
    await db.commit()
    return await rank_retrieval_inputs(inputs, limit=req.page_size, offset=(req.page - 1) * req.page_size,
        vector_weight=req.vector_similarity_weight, similarity_threshold=req.similarity_threshold)
