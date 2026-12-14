"""Read the existing account's relationship using its Open API Key."""
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database import get_db
from backend.routers.pet import private_response
from backend.schemas import open_relationship as wire
from backend.schemas.common import ApiResponse
from backend.schemas.open_response import OPEN_ERRORS, OpenResult
from backend.services.relationship_service import RelationshipService
from backend.utils.open_api_auth import get_current_user_by_api_key

router = APIRouter(
    prefix="/api/open/v1/relationship",
    tags=["open-relationship"],
    responses=OPEN_ERRORS,
    dependencies=[Depends(private_response)],
)
Account = Annotated[int, Depends(get_current_user_by_api_key)]
Database = Annotated[AsyncSession, Depends(get_db)]


@router.get("/status", response_model=OpenResult[wire.RelationshipStatus],
            response_description="当前关系等级、亲密值、进度和情绪")
async def relationship_status(user_id: Account, db: Database):
    return ApiResponse.ok(await RelationshipService(db).get_relationship_info(user_id))


@router.get("/history", response_model=OpenResult[list[wire.GrowthAction]],
            response_description="今日各项行为的亲密值和上限")
async def relationship_history(user_id: Account, db: Database):
    """与 H5 的行为明细一致。今日语音积分、语音上限和总分见 detail.today_growth。"""
    return ApiResponse.ok(await RelationshipService(db).get_growth_history(user_id))


@router.get("/detail", response_model=OpenResult[wire.RelationshipDetail],
            response_description="关系详情、里程碑、升级历史和今日任务（含语音）")
async def relationship_detail(user_id: Account, db: Database):
    # Key auth commits last_used_at when due. End any remaining read snapshot
    # before locking the relationship so history and points see the same settlement.
    if db.in_transaction():
        await db.rollback()
    return ApiResponse.ok(await RelationshipService(db).get_relationship_detail(user_id))


@router.get("/growth-log", response_model=OpenResult[wire.GrowthLogPage],
            response_description="按北京时间查询含今天在内的近七日亲密值明细")
async def relationship_growth_log(
    user_id: Account, db: Database,
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=50),
):
    return ApiResponse.ok(await RelationshipService(db).get_growth_log_paginated(user_id, page, page_size))
