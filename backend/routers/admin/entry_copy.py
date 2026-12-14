"""只有运营和超级管理员可以写。操作日志与对应组在同一事务提交。"""
import json
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.constants import ADMIN_ERR_ENTRY_COPY_CHANGED, ADMIN_ERR_ENTRY_COPY_NOT_FOUND
from backend.database import get_db
from backend.models.entry_copy import EntryCopyGroup as Group
from backend.schemas.common import ApiResponse
from backend.schemas.entry_copy import EntryCopyInput
from backend.services.entry_copy import create_group, edit_group
from backend.utils.admin_auth import log_operation, require_role

router = APIRouter()
WRITERS = ("super_admin", "ops_admin")


def snapshot(row: Group) -> dict:
    return dict(id=row.id, first_text=row.first_text, second_text=row.second_text,
                enabled=row.enabled, deleted=row.deleted)


async def record_change(db, admin, request, action, row, before=None):
    after = snapshot(row)
    await log_operation(
        db, admin, module="entry_copy", action=action, target_description=f"入场文案组 {row.id}",
        before_value=json.dumps(before, ensure_ascii=False) if before else None,
        after_value=json.dumps(after, ensure_ascii=False), request=request,
    )
    # The yield dependency may run its finalizer after the response is sent.
    await db.commit()
    return ApiResponse.ok(after)


@router.get("/groups")
async def groups(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                 deleted: bool = False, admin=require_role(*WRITERS, "observer"),
                 db: AsyncSession = Depends(get_db)):
    visible = Group.deleted.is_(deleted)
    total = await db.scalar(select(func.count()).select_from(Group).where(visible))
    rows = await db.scalars(select(Group).where(visible).order_by(Group.id)
                            .offset((page - 1) * page_size).limit(page_size))
    return ApiResponse.ok(dict(list=[snapshot(r) for r in rows], total=total, page=page, page_size=page_size))


@router.post("/groups")
async def create(body: EntryCopyInput, request: Request, admin=require_role(*WRITERS),
                 db: AsyncSession = Depends(get_db)):
    row = await create_group(db, body)
    return await record_change(db, admin, request, "create", row)


@router.put("/groups/{group_id}")
async def edit(group_id: str, body: EntryCopyInput, request: Request, admin=require_role(*WRITERS),
               db: AsyncSession = Depends(get_db)):
    row = await db.get(Group, group_id, with_for_update=True)
    if not row or row.deleted:
        return ApiResponse.fail(ADMIN_ERR_ENTRY_COPY_NOT_FOUND)
    before = snapshot(row)
    await edit_group(db, row, body)
    return await record_change(db, admin, request, "edit", row, before)


@router.post("/groups/{group_id}/{action}")
async def change_state(group_id: str, action: Literal["enable", "disable", "delete", "restore"],
                       request: Request, confirmed: EntryCopyInput | None = None,
                       admin=require_role(*WRITERS), db: AsyncSession = Depends(get_db)):
    row = await db.get(Group, group_id, with_for_update=True)
    if not row or row.deleted != (action == "restore"):
        return ApiResponse.fail(ADMIN_ERR_ENTRY_COPY_NOT_FOUND)
    if action == "delete" and (
        not confirmed or (confirmed.first_text, confirmed.second_text) != (row.first_text, row.second_text)
    ):
        return ApiResponse.fail(ADMIN_ERR_ENTRY_COPY_CHANGED)
    before = snapshot(row)
    row.deleted = action == "delete"
    row.enabled = action == "enable"
    return await record_change(db, admin, request, action, row, before)
