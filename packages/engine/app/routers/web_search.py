"""Configure the optional DeepSeek fallback independently of chat-model keys."""

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.web_search import SearchSettingsInput, SearchSettingsPublic, SearchTestInput
from app.repositories.research import session_research
from app.repositories.search_settings import (
    public_search_settings, save_search_settings, search_rows, settings_etag, test_connection,
)
from app.repositories.sessions import get_session
from app.services.web_search.providers import search_web
from app.services.web_search.query_privacy import SearchPrivacy
from app.services.web_search.routing import SearchRouter


class _SearchRoute(APIRoute):
    """Do not echo secrets or obsolete provider settings in validation responses."""

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def validate(request):
            try:
                return await handle(request)
            except RequestValidationError as exc:
                field = exc.errors()[0]["loc"][-1]
                detail = {
                    "api_key": "请检查密钥格式，最长 512 个字符",
                    "query": "请输入 1 至 500 个字符的测试检索词",
                }.get(field, "仅支持配置 DeepSeek 搜索 API，请检查设置或刷新页面")
                raise HTTPException(status_code=422, detail=detail) from None

        return validate


router = APIRouter(prefix="/api/research", tags=["research"], route_class=_SearchRoute)


def _check_revision(if_match: str | None, tag: str) -> None:
    if if_match is not None and if_match != tag:
        raise HTTPException(412, "搜索设置已在另一个窗口更改，请刷新后再试")


@router.get("/settings", response_model=SearchSettingsPublic)
async def read_settings(response: Response, db: AsyncSession = Depends(get_db)):
    rows = await search_rows(db)
    response.headers["ETag"] = settings_etag(rows)
    response.headers["Cache-Control"] = "no-store"
    return public_search_settings(rows)


@router.put("/settings", response_model=SearchSettingsPublic)
async def update_settings(data: SearchSettingsInput, response: Response,
                          if_match: str | None = Header(default=None), db: AsyncSession = Depends(get_db)):
    rows = await search_rows(db, lock=True)
    _check_revision(if_match, settings_etag(rows))
    try:
        result = await save_search_settings(db, data, rows=rows)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    response.headers["ETag"] = settings_etag(await search_rows(db))
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post("/test")
async def test_settings(data: SearchTestInput, if_match: str | None = Header(default=None),
                        db: AsyncSession = Depends(get_db)):
    if not SearchPrivacy().accepts(data.query):
        raise HTTPException(status_code=400, detail="测试词可能包含密钥、联系方式或私有链接，请改用公开关键词")
    rows = await search_rows(db)
    _check_revision(if_match, settings_etag(rows))
    try:
        connection = test_connection(data.settings, rows)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    # A manual test never changes live cooldowns or the next discussion's cursor.
    await db.commit()
    attempt, = await SearchRouter().run((connection,), data.query, function=search_web)
    if attempt.status == "failed":
        raise HTTPException(status_code=502, detail=attempt.error or "DeepSeek 搜索测试失败")
    results = attempt.results
    return {"status": "ok" if results else "empty", "result_count": len(results),
            "provider": "deepseek", "elapsed_ms": attempt.elapsed_ms,
            "results": [result.model_dump() for result in results]}


@router.get("/sessions/{session_id}")
async def research_snapshot(session_id: str, db: AsyncSession = Depends(get_db)):
    if not await get_session(db, session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    return await session_research(db, session_id)
