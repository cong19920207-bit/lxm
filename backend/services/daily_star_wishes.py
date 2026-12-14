"""心愿仅本人可读。操作回执不含正文与感想，状态变更与回执同事务。"""

from datetime import date, timedelta, timezone
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool
from sqlalchemy import func, select

from backend.constants.daily_star import (
    ERR_STAR_INVALID,
    ERR_STAR_RATE,
    ERR_STAR_STALE,
    ERR_STAR_UNAVAILABLE,
)
from backend.models.daily_star_private import StarWish, StarWishRateEvent, StarWishReceipt
from backend.services import daily_star_account as account
from backend.services import daily_star_runtime as rt
from backend.services.daily_star_wish_counts import count_receipt

Category = Literal["事业", "财富", "感情", "旅行", "成长", "生活", "其他"]
Action = Literal["edit", "realize", "reflect", "undo", "archive", "restore", "delete"]
Filter = Literal["all", "pending", "realized", "archived"]
CREATE_PER_MINUTE = 10
CREATE_WINDOW = timedelta(seconds=60)


class Create(account.BoundRequest):
    request_id: UUID
    body: str = Field(max_length=220)
    category: Category | None = None
    expected_date: date | None = None


class Change(account.BoundRequest):
    request_id: UUID
    version: int = Field(ge=1, strict=True)
    action: Action
    body: str | None = Field(default=None, max_length=220)
    category: Category | None = None
    expected_date: date | None = None
    reflection: str | None = Field(default=None, max_length=220)
    confirmed: StrictBool = Field(default=False, description="删除或撤销实现须明确传 JSON 布尔值 true。")


class WishConflict(rt.StarGateError):
    def __init__(self, row):
        super().__init__(ERR_STAR_STALE)
        self.latest = {"id": row.id, "status": row.status, "archived": row.archived, "version": row.version}


def clean(value, *, optional=False):
    text = (value or "").strip()
    if (not optional and not text) or len(text) > 200:
        raise rt.StarGateError(ERR_STAR_INVALID)
    return text or None


def stamp(value):
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def view(row):
    return {
        "id": row.id,
        "body": row.body,
        "status": row.status,
        "version": row.version,
        "archived": row.archived,
        "category": row.category,
        "expected_date": str(row.expected_date) if row.expected_date else None,
        "realized_at": stamp(row.realized_at),
        "reflection": row.reflection,
        "created_at": stamp(row.created_at),
    }


async def owned(db, uid, wish_id, lock=False):
    query = select(StarWish).where(StarWish.user_id == uid, StarWish.id == wish_id)
    row = await db.scalar(query.with_for_update() if lock else query)
    if not row:
        raise rt.StarGateError(ERR_STAR_UNAVAILABLE)
    return row


async def list_wishes(db, uid, scope, page, page_size):
    generation = await account.owner_state(db, uid, "wish.read")
    query = select(StarWish).where(StarWish.user_id == uid, StarWish.archived.is_(scope == "archived"))
    if scope in ("pending", "realized"):
        query = query.where(StarWish.status == scope)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    rows = await db.scalars(
        query.order_by(StarWish.created_at.desc(), StarWish.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    summary = dict(
        (
            await db.execute(
                select(StarWish.status, func.count())
                .where(StarWish.user_id == uid, StarWish.archived.is_(False))
                .group_by(StarWish.status)
            )
        ).all()
    )
    return {
        "list": [view(r) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "summary": {s: summary.get(s, 0) for s in ("pending", "realized")},
        "account_id": uid,
        "generation": generation,
    }


async def receipt(db, uid, body, action, wish_id=None):
    r = await db.get(StarWishReceipt, (uid, body.generation, str(body.request_id)), with_for_update=True)
    if r and (action != r.action or (wish_id is not None and r.wish_id != wish_id)):
        raise rt.StarGateError(ERR_STAR_STALE)
    return r


async def record(db, uid, body, row, action, now, day):
    receipt = StarWishReceipt(
        user_id=uid,
        generation=body.generation,
        request_id=str(body.request_id),
        wish_id=row.id,
        action=action,
        occurred_at=now,
        business_date=day,
    )
    db.add(receipt)
    await db.flush()
    await count_receipt(db, receipt)
    return receipt


async def create(db, uid, body, clock):
    await account.owner_state(db, uid, "wish.write", request=body, lock=True)
    prior = await receipt(db, uid, body, "create")
    if prior:
        return {"wish": view(await owned(db, uid, prior.wish_id))}
    instant = clock()
    day = rt.business_day(lambda: instant)
    now = instant.astimezone(timezone.utc).replace(tzinfo=None)
    if body.expected_date and body.expected_date < day:
        raise rt.StarGateError(ERR_STAR_INVALID)
    text = clean(body.body)
    # 鉴权可能已建立旧快照。持有账号锁后做当前读，清空代次不影响滚动窗口。
    recent = await db.scalars(
        select(StarWishRateEvent.id)
        .where(StarWishRateEvent.user_id == uid, StarWishRateEvent.accepted_at > now - CREATE_WINDOW)
        .limit(CREATE_PER_MINUTE)
        .with_for_update()
    )
    if len(recent.all()) >= CREATE_PER_MINUTE:
        raise rt.StarGateError(ERR_STAR_RATE)
    row = StarWish(
        user_id=uid,
        request_id=str(body.request_id),
        body=text,
        category=body.category,
        expected_date=body.expected_date,
        status="pending",
        archived=False,
        version=1,
        created_at=now,
        updated_at=now,
    )
    db.add_all([row, StarWishRateEvent(user_id=uid, accepted_at=now)])
    await db.flush()
    await record(db, uid, body, row, "create", now, day)
    template = await rt.reviewed_template("blessing", db)
    result = {"wish": view(row)}
    if template and isinstance(template.get("text"), str) and template["text"].strip():
        result["blessing"] = template["text"]
    await db.commit()
    return result


async def change(db, uid, wish_id, body, clock):
    action = body.action
    await account.owner_state(
        db, uid, "wish.delete" if action == "delete" else "wish.write", request=body, lock=True
    )
    if action in ("delete", "undo") and not body.confirmed:
        raise rt.StarGateError(ERR_STAR_INVALID)
    if await receipt(db, uid, body, action, wish_id):
        return {"deleted": True} if action == "delete" else {"wish": view(await owned(db, uid, wish_id))}
    row = await owned(db, uid, wish_id, lock=True)
    if row.version != body.version:
        raise WishConflict(row)
    extra = body.model_fields_set & {"body", "category", "expected_date", "reflection"}
    permitted = {
        "edit": {"body", "category", "expected_date"},
        "realize": {"reflection"},
        "reflect": {"reflection"},
    }.get(action, set())
    if (
        extra - permitted
        or (action == "edit" and not extra)
        or (action == "reflect" and "reflection" not in extra)
    ):
        raise rt.StarGateError(ERR_STAR_INVALID)
    instant = clock()
    day = rt.business_day(lambda: instant)
    now = instant.astimezone(timezone.utc).replace(tzinfo=None)
    if action == "delete":
        await db.delete(row)
    elif action == "restore" and row.archived:
        row.archived = False
    elif row.archived:
        raise rt.StarGateError(ERR_STAR_INVALID)
    elif action == "archive":
        row.archived = True
    elif action == "edit" and row.status == "pending":
        if (
            "expected_date" in extra
            and body.expected_date
            and body.expected_date != row.expected_date
            and body.expected_date < day
        ):
            raise rt.StarGateError(ERR_STAR_INVALID)
        for key in extra:
            setattr(row, key, clean(body.body) if key == "body" else getattr(body, key))
    elif action == "realize" and row.status == "pending":
        row.reflection = clean(body.reflection, optional=True)
        row.status, row.realized_at = "realized", now
    elif action == "reflect" and row.status == "realized":
        row.reflection = clean(body.reflection, optional=True)
    elif action == "undo" and row.status == "realized":
        row.status, row.realized_at, row.reflection = "pending", None, None
    else:
        raise rt.StarGateError(ERR_STAR_INVALID)
    if action != "delete":
        row.version += 1
        row.updated_at = now
    await record(db, uid, body, row, action, now, day)
    await db.commit()
    return {"deleted": True} if action == "delete" else {"wish": view(row)}
