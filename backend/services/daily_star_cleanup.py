"""按账号整组清理，受理与处理状态可查，成功回执与删除/代次切换原子提交。"""

import hmac
from datetime import timezone
from hashlib import sha256
from uuid import UUID

from pydantic import StrictBool
from sqlalchemy import delete, select

from backend.config import get_jwt_secret
from backend.constants.daily_star import (
    ERR_STAR_INVALID,
    ERR_STAR_STALE,
    ERR_STAR_UNAVAILABLE,
)
from backend.models.daily_star import StarTask
from backend.models.daily_star_private import (
    StarAccountFence,
    StarAccountSign,
    StarPersonalMessage,
    StarTarotDayUse,
    StarTarotDraw,
    StarWish,
    StarWishDayActor,
    StarWishReceipt,
)
from backend.services import daily_star_account as account
from backend.services import daily_star_admin as admin
from backend.services import daily_star_runtime as rt


class Clear(account.BoundRequest):
    operation_id: UUID
    confirmed: StrictBool


def owner_binding(uid, op):
    return hmac.new(get_jwt_secret().encode(), f"star:clear:{op}:{uid}".encode(), sha256).hexdigest()


def summary(task):
    return {
        "operation_id": task.id,
        "state": task.status,
        "categories": ["sign", "tarot", "wish", "personal"],
        "processed_at": task.finished_at.replace(tzinfo=timezone.utc).isoformat()
        if task.finished_at
        else None,
    }


async def get_operation(db, uid, op, *, lock=False):
    task = await db.get(StarTask, str(op), with_for_update=lock, populate_existing=True)
    if task and (
        task.kind != "cleanup"
        or not hmac.compare_digest(task.versions.get("binding", ""), owner_binding(uid, op))
    ):
        raise rt.StarGateError(ERR_STAR_UNAVAILABLE)
    return task


async def clear_account(sessions, uid, body, clock=rt.utc_now):
    if not body.confirmed or body.account_id != uid:
        raise rt.StarGateError(ERR_STAR_INVALID)
    op = str(body.operation_id)
    async with sessions.begin() as db:
        generation = await account.owner_state(db, uid, "account.clear", lock=True)
        task = await get_operation(db, uid, op, lock=True)
        if task:
            if task.versions["from"] != body.generation:
                raise rt.StarGateError(ERR_STAR_STALE)
            if task.status == "success":
                return summary(task)
        else:
            if generation != body.generation:
                raise rt.StarGateError(ERR_STAR_STALE)
            task = StarTask(
                id=op,
                task_key=f"cleanup:{op}",
                kind="cleanup",
                business_date=rt.business_day(clock),
                status="accepted",
                versions={"binding": owner_binding(uid, op), "from": body.generation},
            )
            db.add(task)
    async with sessions.begin() as db:
        task = await get_operation(db, uid, op, lock=True)
        if task.status == "success":
            return summary(task)
        task.status, task.started_at = (
            "processing",
            task.started_at or clock().astimezone(timezone.utc).replace(tzinfo=None),
        )
    try:
        async with sessions() as db:
            actual = await account.owner_state(db, uid, "account.clear", lock=True)
            task = await get_operation(db, uid, op, lock=True)
            if task.status == "success":
                return summary(task)
            if actual != body.generation:
                raise rt.StarGateError(ERR_STAR_STALE)
            day = rt.business_day(clock)

            async def apply(session, op_id):
                from backend.services.daily_star_tarot_trace import mark

                drawn = await session.execute(
                    select(StarTarotDraw.request_id, StarTarotDraw.business_date).where(
                        StarTarotDraw.user_id == uid
                    )
                )
                for request_id, target_day in drawn:
                    await mark(session, uid, request_id, target_day, "cleared", clock)
                for model in (StarAccountSign, StarPersonalMessage, StarTarotDraw, StarWish, StarWishReceipt):
                    await session.execute(delete(model).where(model.user_id == uid))
                for model in (StarTarotDayUse, StarWishDayActor):
                    await session.execute(
                        delete(model).where(model.user_id == uid, model.business_date < day)
                    )
                fence = await session.get(StarAccountFence, uid, with_for_update=True)
                if fence is None:
                    session.add(StarAccountFence(user_id=uid, generation=actual + 1))
                else:
                    fence.generation = actual + 1
                task.status, task.operation_id, task.error_code = "success", op_id, None
                task.finished_at = clock().astimezone(timezone.utc).replace(tzinfo=None)

            await admin.audited(
                db,
                admin.Actor("user", uid, "owner"),
                "account.clear",
                operation_id=op,
                target_type="cleanup",
                target_id=op,
                reason="user_request",
                work=apply,
                business_date=task.business_date,
                source_version=actual,
                target_version=actual + 1,
                request={"confirmed": True},
            )
            return summary(task)
    except (admin.StarAdminError, rt.StarGateError) as exc:
        async with sessions.begin() as db:
            task = await get_operation(db, uid, op, lock=True)
            if task.status != "success":
                task.status, task.error_code = (
                    "failed",
                    "stale" if isinstance(exc, rt.StarGateError) else "unavailable",
                )
        raise rt.StarGateError(
            ERR_STAR_STALE if isinstance(exc, rt.StarGateError) else ERR_STAR_UNAVAILABLE
        ) from None
