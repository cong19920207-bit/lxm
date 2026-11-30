"""H5 每日星语。所有公共读取共用项目可选鉴权策略。"""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from backend.database import async_session_maker, get_db
from backend.models.daily_star import StarPublicDay
from backend.redis_client import get_redis
from backend.schemas.common import ApiResponse
from backend.services import daily_star_account as account
from backend.services import daily_star_personal as personal
from backend.services import daily_star_read as read
from backend.services import daily_star_runtime as rt
from backend.services import daily_star_tarot as tarot
from backend.services import daily_star_wishes as wishes
from backend.utils.auth_middleware import get_current_user, get_current_user_optional


class StarRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def dispatch(request):
            try:
                response = await handler(request)
            except wishes.WishConflict as exc:
                response = JSONResponse(ApiResponse.fail(exc.code, data=exc.latest).model_dump())
            except rt.StarGateError as exc:
                response = JSONResponse(ApiResponse.fail(exc.code).model_dump())
            except SQLAlchemyError:
                if "/me/wishes" not in request.url.path:
                    raise
                response = JSONResponse(ApiResponse.fail(10902).model_dump())
            except RequestValidationError:
                if "/me/wishes" not in request.url.path:
                    raise
                response = JSONResponse({"detail": "请核对心愿字段"}, status_code=422)
            if "/me/" in request.url.path:
                response.headers["Cache-Control"] = "private, no-store"
            return response

        return dispatch


router = APIRouter(prefix="/api/daily-star", tags=["每日星语"], route_class=StarRoute)


def star_clock():
    return rt.utc_now


@router.get("/scope", response_model=ApiResponse)
async def scope(_=Depends(get_current_user_optional), db=Depends(get_db), clock=Depends(star_clock)):
    switches = await rt.read_switches(db)
    return ApiResponse.ok(
        {
            **switches.public_scope(),
            "date": rt.business_day(clock).isoformat(),
            "default_sign": read.calendar_sign(rt.business_day(clock)),
        }
    )


@router.get("/today", response_model=ApiResponse)
async def today(
    sign: read.Sign | None = None,
    _=Depends(get_current_user_optional),
    db=Depends(get_db),
    cache=Depends(get_redis),
    clock=Depends(star_clock),
):
    try:
        rt.require_open(await rt.read_switches(db), "public.today", "guest")
    except rt.StarGateError as exc:
        return ApiResponse.fail(exc.code)
    day = rt.business_day(clock)
    default = read.calendar_sign(day)
    public = await read.public_entry(db, cache, day, sign.value if sign else default)
    return ApiResponse.ok({**public, "default_sign": default})


@router.get("/history", response_model=ApiResponse)
async def history(
    sign: read.Sign,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    _=Depends(get_current_user_optional),
    db=Depends(get_db),
    cache=Depends(get_redis),
    clock=Depends(star_clock),
):
    try:
        rt.require_open(await rt.read_switches(db), "public.history", "guest")
    except rt.StarGateError as exc:
        return ApiResponse.fail(exc.code)
    day = rt.business_day(clock)
    query = select(StarPublicDay.business_date).where(
        StarPublicDay.business_date.between(day - timedelta(days=29), day),
        StarPublicDay.sign == sign.value,
        StarPublicDay.active_version.is_not(None),
    )
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    days = await db.scalars(
        query.order_by(StarPublicDay.business_date.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    items = []
    for target in days:
        entry = await read.public_entry(db, cache, target, sign.value)
        item = {
            "id": f"{target}:{sign.value}",
            "date": str(target),
            "sign": sign.value,
            "available": entry["available"],
        }
        if entry["available"]:
            content = entry["content"]
            item.update(
                version=entry["version"],
                source=entry["source"],
                summary=content.get("theme") or content.get("text"),
            )
            if "keyword" in content:
                item["keyword"] = content["keyword"]
        items.append(item)
    return ApiResponse.ok({"list": items, "total": total, "page": page, "page_size": page_size})


@router.get("/history/{day}", response_model=ApiResponse)
async def history_detail(
    day: date,
    sign: read.Sign,
    _=Depends(get_current_user_optional),
    db=Depends(get_db),
    cache=Depends(get_redis),
    clock=Depends(star_clock),
):
    try:
        rt.require_open(await rt.read_switches(db), "public.history", "guest")
    except rt.StarGateError as exc:
        return ApiResponse.fail(exc.code)
    if not 0 <= (rt.business_day(clock) - day).days < 30:
        return ApiResponse.ok({"date": str(day), "sign": sign.value, "available": False})
    return ApiResponse.ok(await read.public_entry(db, cache, day, sign.value))


@router.get("/me/sign", response_model=ApiResponse)
async def get_sign(uid=Depends(get_current_user), db=Depends(get_db)):
    try:
        return ApiResponse.ok(await account.sign_state(db, uid))
    except rt.StarGateError as exc:
        return ApiResponse.fail(exc.code)


@router.put("/me/sign", response_model=ApiResponse)
async def save_sign(
    body: account.SignSelection, uid=Depends(get_current_user), db=Depends(get_db), clock=Depends(star_clock)
):
    try:
        return ApiResponse.ok(await account.sign_state(db, uid, body, clock))
    except rt.StarGateError as exc:
        return ApiResponse.fail(exc.code)


@router.get("/me/tarot", response_model=ApiResponse)
async def tarot_today(uid=Depends(get_current_user), db=Depends(get_db), clock=Depends(star_clock)):
    return ApiResponse.ok(await tarot.today(db, uid, clock))


@router.post("/me/tarot", response_model=ApiResponse)
async def tarot_draw(
    body: tarot.DrawRequest, uid=Depends(get_current_user), db=Depends(get_db), clock=Depends(star_clock)
):
    return ApiResponse.ok(await tarot.draw(db, uid, body, clock))


@router.get("/me/tarot/history", response_model=ApiResponse)
async def tarot_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    uid=Depends(get_current_user),
    db=Depends(get_db),
):
    return ApiResponse.ok(await tarot.history(db, uid, page, page_size))


@router.get("/me/tarot/history/{request_id}", response_model=ApiResponse)
async def tarot_history_detail(request_id: tarot.UUID, uid=Depends(get_current_user), db=Depends(get_db)):
    return ApiResponse.ok(await tarot.detail(db, uid, request_id))


@router.get("/me/wishes", response_model=ApiResponse)
async def wish_list(
    scope: wishes.Filter = "all",
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    uid=Depends(get_current_user),
    db=Depends(get_db),
):
    return ApiResponse.ok(await wishes.list_wishes(db, uid, scope, page, page_size))


@router.get("/me/wishes/{wish_id}", response_model=ApiResponse)
async def wish_detail(wish_id: int, uid=Depends(get_current_user), db=Depends(get_db)):
    await account.owner_state(db, uid, "wish.read")
    return ApiResponse.ok(wishes.view(await wishes.owned(db, uid, wish_id)))


@router.post("/me/wishes", response_model=ApiResponse)
async def wish_create(
    body: wishes.Create, uid=Depends(get_current_user), db=Depends(get_db), clock=Depends(star_clock)
):
    return ApiResponse.ok(await wishes.create(db, uid, body, clock))


@router.post("/me/wishes/{wish_id}", response_model=ApiResponse)
async def wish_change(
    wish_id: int,
    body: wishes.Change,
    uid=Depends(get_current_user),
    db=Depends(get_db),
    clock=Depends(star_clock),
):
    return ApiResponse.ok(await wishes.change(db, uid, wish_id, body, clock))


def star_sessions():
    return async_session_maker


@router.get("/me/greeting", response_model=ApiResponse)
async def private_greeting(uid=Depends(get_current_user), db=Depends(get_db), clock=Depends(star_clock)):
    return ApiResponse.ok(await personal.read(db, uid, clock))


@router.post("/me/greeting", response_model=ApiResponse)
async def request_greeting(
    body: personal.Visit,
    uid=Depends(get_current_user),
    sessions=Depends(star_sessions),
    cache=Depends(get_redis),
    clock=Depends(star_clock),
):
    return ApiResponse.ok(await personal.visit(sessions, uid, body, clock=clock, cache=cache))


from backend.services import daily_star_cleanup as cleanup


@router.get("/me/cleanup", response_model=ApiResponse)
async def cleanup_scope(uid=Depends(get_current_user), db=Depends(get_db)):
    generation = await account.owner_state(db, uid, "account.clear")
    return ApiResponse.ok({"account_id": uid, "generation": generation})


@router.get("/me/cleanup/{operation_id}", response_model=ApiResponse)
async def cleanup_status(operation_id: cleanup.UUID, uid=Depends(get_current_user), db=Depends(get_db)):
    task = await cleanup.get_operation(db, uid, operation_id)
    if not task:
        return ApiResponse.fail(10902)
    return ApiResponse.ok(cleanup.summary(task))


@router.post("/me/cleanup", response_model=ApiResponse)
async def clear_private(
    body: cleanup.Clear,
    uid=Depends(get_current_user),
    sessions=Depends(star_sessions),
    clock=Depends(star_clock),
):
    return ApiResponse.ok(await cleanup.clear_account(sessions, uid, body, clock))


from backend.services import daily_star_asset_response as asset_response


@router.get("/assets/{version}/{card}/{digest}")
async def tarot_asset(
    version: str, card: str, digest: str, db=Depends(get_db), bucket=Depends(asset_response.bucket_factory)
):
    return await asset_response.image_response(db, version, card, digest, bucket)
