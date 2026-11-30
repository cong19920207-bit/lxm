"""受控写请求、版本校验与模块回执。"""

from datetime import date
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from backend.models.daily_star import StarAdminReceipt, StarOperation, StarTask
from backend.services import daily_star_admin as sec


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    reason: str = Field(min_length=1, max_length=32)
    expected: str | int | None = None
    target: int | str | None = None
    confirmed: bool = Field(default=False, strict=True)
    confirmation: str | None = None
    value: dict[str, Any] = Field(default_factory=dict)


def invalid():
    raise sec.StarAdminError(sec.ADMIN_ERR_STAR_INVALID)


def matches(expected, actual):
    if expected is None or str(expected) != str(actual):
        raise sec.StarAdminError(sec.ADMIN_ERR_STAR_CONFLICT)


def confirm(body, target):
    if not body.confirmed or body.reason not in sec.REASONS:
        invalid()
    matches(body.target, target)


async def commit(
    db, actor, action, kind, key, body, work, *, day: date | None = None, verb: str | None = None
):
    # 身份读取可能已建立 MySQL 一致性快照。业务写锁必须在新的事务中读取最新版本。
    if db.in_transaction() and not (db.new or db.dirty or db.deleted):
        await db.rollback()

    async def persist(session, oid):
        result = await work(session, oid)
        session.add(StarAdminReceipt(operation_id=oid, result=result))

    request = body.model_dump(mode="json")
    if verb is not None:
        request["verb"] = verb
    oid = await sec.audited(
        db,
        actor,
        action,
        operation_id=str(body.operation_id),
        target_type=kind,
        target_id=key,
        reason=body.reason,
        source_version=body.expected,
        target_version=body.target,
        business_date=day,
        request=request,
        work=persist,
    )
    return await receipt(db, actor, oid)


async def receipt(db, actor, oid):
    op = await db.get(StarOperation, oid)
    row = await db.get(StarAdminReceipt, oid)
    visible = op and (actor.role in {"super_admin", "observer"} or sec.allowed(actor.role, op.action))
    if not row or not visible:
        raise HTTPException(404, "未找到此操作")
    result = {**row.result, "operation_id": oid}
    if result.get("items"):
        jobs = list(
            await db.scalars(
                select(StarTask).where(StarTask.operation_id == oid, StarTask.kind == "admin.public")
            )
        )
        by_id = {job.id: job for job in jobs}
        result["items"] = [
            {
                **item,
                **(
                    {
                        "state": by_id[item["job_id"]].status,
                        "result": by_id[item["job_id"]].versions.get("result"),
                    }
                    if item.get("job_id") in by_id
                    else {}
                ),
            }
            for item in result["items"]
        ]
    return result
