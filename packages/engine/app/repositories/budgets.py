"""Atomic updates of the user's per-round limits across local clients."""
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.run_budget import BudgetLimits, BudgetSettings


async def get_limits(db: AsyncSession) -> BudgetLimits:
    stored = await db.get(BudgetSettings, "default")
    return BudgetLimits.model_validate(stored) if stored else BudgetLimits()


async def put_limits(db: AsyncSession, data: BudgetLimits) -> BudgetLimits:
    changed = data.model_dump(exclude_unset=True)
    if not changed:
        return await get_limits(db)

    # An empty workspace has the API defaults. The older ORM column defaults
    # deliberately refer to legacy workspaces and must not be used here.
    initial = {"id": "default", **data.model_dump()}
    if db.get_bind().dialect.name == "mysql":
        stmt = mysql_insert(BudgetSettings).values(**initial).on_duplicate_key_update(**changed)
    else:
        stmt = sqlite_insert(BudgetSettings).values(**initial).on_conflict_do_update(
            index_elements=["id"], set_=changed)
    await db.execute(stmt)
    stored = await db.get(BudgetSettings, "default", populate_existing=True)
    return BudgetLimits.model_validate(stored)
