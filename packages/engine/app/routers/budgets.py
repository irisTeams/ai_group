"""Workspace-wide round budgets, keeping the existing HTTP contract."""
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.run_budget import BudgetLimits
from app.repositories.budgets import get_limits, put_limits


router = APIRouter(prefix="/api/research", tags=["budgets"])


@router.get("/budget")
async def read_budget(db: AsyncSession = Depends(get_db)) -> BudgetLimits:
    return await get_limits(db)


@router.put("/budget")
async def update_budget(data: BudgetLimits, db: AsyncSession = Depends(get_db)) -> BudgetLimits:
    return await put_limits(db, data)
