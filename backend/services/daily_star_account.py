"""本人私有读写均绑定同一账号。账号行锁串行化首次写入和清理。"""

from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from backend.constants.daily_star import ERR_STAR_STALE
from backend.models.daily_star_private import StarAccountFence, StarAccountSign
from backend.models.user import User
from backend.services import daily_star_activity
from backend.services import daily_star_runtime as rt
from backend.services.daily_star_read import Sign


class BoundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: int = Field(gt=0, strict=True)
    generation: int = Field(ge=0, strict=True)


class SignSelection(BoundRequest):
    sign: Sign
    request_id: UUID | None = None


async def owner_state(db, uid, action, *, request=None, lock=False):
    rt.require_open(await rt.read_switches(db, lock=lock), action, "owner")
    if request is not None and request.account_id != uid:
        raise rt.StarGateError(ERR_STAR_STALE)
    query = select(User.id).where(User.id == uid)
    if await db.scalar(query.with_for_update() if lock else query) is None:
        raise rt.StarGateError(ERR_STAR_STALE)
    fence = await db.get(StarAccountFence, uid, with_for_update=lock, populate_existing=True)
    generation = fence.generation if fence else 0
    if request is not None and generation != request.generation:
        raise rt.StarGateError(ERR_STAR_STALE)
    return generation


async def sign_state(db, uid, selection=None, clock=rt.utc_now):
    generation = await owner_state(db, uid, "sign.save", request=selection, lock=selection is not None)
    current = await db.get(StarAccountSign, uid, with_for_update=selection is not None)
    if (
        selection
        and (selection.request_id is not None or current is None or current.sign != selection.sign.value)
        and await daily_star_activity.record(
            db, uid, rt.business_day(clock), "select", selection.request_id or uuid4(), clock()
        )
    ):
        if current is None:
            current = StarAccountSign(user_id=uid, sign=selection.sign.value)
            db.add(current)
        else:
            current.sign = selection.sign.value
        await db.commit()
    return {"account_id": uid, "generation": generation, "sign": current.sign if current else None}
