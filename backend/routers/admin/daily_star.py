"""每日星语管理后台，所有分区复用后台身份、实时动作权限与模块审计。"""

from datetime import date, timedelta, timezone
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy import select

from backend.database import get_db
from backend.models.daily_star import StarTarotDeck
from backend.redis_client import get_redis
from backend.routers.daily_star import star_clock, star_sessions
from backend.schemas.common import ApiResponse
from backend.services import daily_star_admin as sec
from backend.services import daily_star_admin_retry as retry
from backend.services import daily_star_admin_work as work
from backend.services import daily_star_asset_response as asset_response
from backend.services import daily_star_configuration as configuration
from backend.services import daily_star_deck_admin as library
from backend.services import daily_star_editor as editor
from backend.services import daily_star_llm as llm
from backend.services import daily_star_reports as reports
from backend.services import daily_star_runtime as rt
from backend.services import daily_star_trials as trials


class StarAdminRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def dispatch(request):
            try:
                response = await handler(request)
            except sec.StarAdminError as exc:
                response = JSONResponse(
                    ApiResponse.fail(exc.code).model_dump(),
                    status_code=409 if exc.code == sec.ADMIN_ERR_STAR_CONFLICT else 400,
                )
            except rt.StarGateError as exc:
                response = JSONResponse(ApiResponse.fail(exc.code).model_dump(), status_code=409)
            except RequestValidationError:
                response = JSONResponse(
                    ApiResponse.fail(sec.ADMIN_ERR_STAR_INVALID).model_dump(), status_code=422
                )
            except HTTPException as exc:
                if not isinstance(exc.detail, dict):
                    raise
                response = JSONResponse(
                    ApiResponse.fail(
                        sec.ADMIN_ERR_STAR_INVALID, exc.detail.get("message"), exc.detail
                    ).model_dump(),
                    status_code=exc.status_code,
                )
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return dispatch


router = APIRouter(prefix="/api/admin/daily-star", tags=["后台·每日星语"], route_class=StarAdminRoute)


@router.get("/permissions")
async def permissions(actor=Depends(sec.access("read"))):
    return ApiResponse.ok(
        {"role": actor.role, "actions": sorted(k for k in sec.PERMISSIONS if sec.allowed(actor.role, k))}
    )


def star_sender():
    return llm.request_once


@router.get("/operations/{oid}")
async def operation(oid: UUID, actor=Depends(sec.access("read")), db=Depends(get_db)):
    return ApiResponse.ok(await work.receipt(db, actor, str(oid)))


@router.get("/content")
async def content(
    day: date | None = None,
    sign: str | None = None,
    front: str | None = None,
    state: str | None = None,
    actor=Depends(sec.access("draft.read")),
    db=Depends(get_db),
    clock=Depends(star_clock),
):
    today = rt.business_day(clock)
    rows = await editor.rows(db, day or today, today)
    return ApiResponse.ok(
        {
            "day": day or today,
            "today": today,
            "rows": [
                r
                for r in rows
                if (not sign or r["sign"] == sign)
                and (not front or r["front"] == front)
                and (not state or r["state"] == state)
            ],
        }
    )


@router.get("/content/{day}/batch/preview")
async def batch_preview(
    day: date,
    sign: str | None = None,
    mode: str = "retry",
    actor=Depends(sec.access("task.retry")),
    db=Depends(get_db),
    clock=Depends(star_clock),
):
    return ApiResponse.ok(await retry.preview(db, actor, day, sign, mode, clock))


@router.post("/content/{day}/batch/run")
async def batch_run(
    day: date,
    body: work.Change,
    background: BackgroundTasks,
    sign: str | None = None,
    mode: str = "retry",
    actor=Depends(sec.access("task.retry")),
    db=Depends(get_db),
    clock=Depends(star_clock),
    cache=Depends(get_redis),
    sessions=Depends(star_sessions),
    send=Depends(star_sender),
):
    if mode not in {"generate", "retry"}:
        work.invalid()
    result = await retry.submit(db, actor, day, sign, mode, body, clock)
    background.add_task(
        retry.process, sessions, clock=clock, cache=cache, send=send, operation_id=result["operation_id"]
    )
    return ApiResponse.ok(result)


@router.get("/content/{day}/{sign}")
async def detail(
    day: date,
    sign: str,
    actor=Depends(sec.access("draft.read")),
    db=Depends(get_db),
    clock=Depends(star_clock),
):
    return ApiResponse.ok(await editor.detail(db, actor, day, sign, rt.business_day(clock)))


@router.post("/content/{day}/{sign}/{verb}")
async def change(
    day: date,
    sign: str,
    verb: str,
    body: work.Change,
    actor=Depends(sec.access("read")),
    db=Depends(get_db),
    cache=Depends(get_redis),
    clock=Depends(star_clock),
):
    return ApiResponse.ok(await editor.change(db, actor, day, sign, verb, body, clock=clock, cache=cache))


@router.get("/decks")
async def deck_index(actor=Depends(sec.access("draft.read")), db=Depends(get_db)):
    rows = await db.scalars(
        select(StarTarotDeck).order_by(StarTarotDeck.created_at.desc(), StarTarotDeck.version)
    )
    return ApiResponse.ok(
        [{"version": d.version, "state": d.state, "created_at": d.created_at} for d in rows]
    )


@router.post("/decks/{version}/create")
async def create_deck(
    version: str, body: work.Change, actor=Depends(sec.access("deck.edit")), db=Depends(get_db)
):
    return ApiResponse.ok(await library.create(db, actor, version, body))


@router.get("/decks/{version}")
async def deck_detail(
    version: str, actor=Depends(sec.access("draft.read")), db=Depends(get_db), cache=Depends(get_redis)
):
    return ApiResponse.ok(await library.report(db, version, cache))


@router.get("/decks/{version}/impact")
async def deck_impact(
    version: str, card: str, part: str, actor=Depends(sec.access("draft.read")), db=Depends(get_db)
):
    return ApiResponse.ok(await library.impact(db, version, card, part))


@router.get("/decks/{version}/images/{card}/{digest}")
async def deck_image(
    version: str,
    card: str,
    digest: str,
    actor=Depends(sec.access("draft.read")),
    db=Depends(get_db),
    bucket=Depends(asset_response.bucket_factory),
):
    return await asset_response.image_response(db, version, card, digest, bucket, draft=True)


@router.post("/decks/{version}/images/{card}")
async def deck_upload(
    version: str,
    card: str,
    meta: str = Form(...),
    image: UploadFile = File(...),
    actor=Depends(sec.access("deck.edit")),
    db=Depends(get_db),
    bucket=Depends(asset_response.bucket_factory),
):
    try:
        body = work.Change.model_validate_json(meta)
    except ValidationError:
        work.invalid()
    data = await image.read(2 * 1024 * 1024 + 1)
    if image.content_type != "image/webp" or len(data) > 2 * 1024 * 1024:
        work.invalid()
    return ApiResponse.ok(await library.attach(db, actor, version, card, body, data, bucket))


@router.post("/decks/{version}/{verb}")
async def deck_action(
    version: str,
    verb: str,
    body: work.Change,
    actor=Depends(sec.access("read")),
    db=Depends(get_db),
    cache=Depends(get_redis),
):
    return ApiResponse.ok(await library.modify(db, actor, version, verb, body, cache))


@router.get("/config/{path}")
async def config_view(
    path: str,
    actor=Depends(sec.access("draft.read")),
    db=Depends(get_db),
    clock=Depends(star_clock),
    send=Depends(star_sender),
):
    data = await configuration.read(db, path, clock)
    if path.startswith("model-"):
        available = True
        if send is llm.request_once:
            try:
                llm.provider_endpoint()
            except llm.ProviderUnavailable:
                available = False
        data["capability"] = {
            "available": available,
            "models": ["deepseek-v4-pro", "deepseek-flash"],
            "thinking": ["default", "on", "off"],
        }
    return ApiResponse.ok(data)


@router.post("/config/{path}/{verb}")
async def config_change(
    path: str,
    verb: str,
    body: work.Change,
    actor=Depends(sec.access("read")),
    db=Depends(get_db),
    clock=Depends(star_clock),
    cache=Depends(get_redis),
    sessions=Depends(star_sessions),
    send=Depends(star_sender),
):
    if verb == "trial":
        if not sec.allowed(actor.role, "model.run"):
            raise HTTPException(403)
        return ApiResponse.ok(await trials.run(db, sessions, actor, path, body, clock, cache, send))
    if (
        verb == "publish"
        and path.startswith("model-")
        and send is llm.request_once
        and sec.allowed(actor.role, "model.publish")
    ):
        try:
            llm.provider_endpoint()
        except llm.ProviderUnavailable:
            configuration.bad("model", "模型连接配置暂不可用")
    return ApiResponse.ok(await configuration.change(db, actor, path, verb, body, clock, cache))


@router.get("/runs/summary")
async def run_summary(
    day: date | None = None, days: int | None = None, actor=Depends(sec.access("read")), db=Depends(get_db), clock=Depends(star_clock)
):
    target = day or rt.business_day(clock)
    if days is not None and days not in (1,7,30):
        raise HTTPException(422,"周期须为 1、7 或 30 天")
    data = await reports.summary(db, target, clock)
    if days is not None:
        from backend.services import analytics_star
        from backend.services.analytics_coverage import CoverageWindow
        now = data["as_of"].astimezone(timezone.utc).replace(tzinfo=None)
        first = target - timedelta(days=days-1)
        data["period"] = await db.run_sync(analytics_star.summary,first,target,now)
        def provenance(session):
            day_window = CoverageWindow(session,target,target,now)
            live = CoverageWindow(session,rt.business_day(clock),rt.business_day(clock),now)
            return {**{k:day_window.for_metric("star."+k).describe() for k in ("content","generation","model_usage")},
                    "wish_stock":live.for_metric("star.wish_stock").describe()}
        data["business_coverage"] = await db.run_sync(provenance)
    return ApiResponse.ok(data)


@router.get("/runs/tasks")
async def run_tasks(
    day: date | None = None,
    path: str | None = None,
    sign: str | None = None,
    state: str | None = None,
    prompt_version: str | None = None,
    actor=Depends(sec.access("task.read")),
    db=Depends(get_db),
    clock=Depends(star_clock),
):
    return ApiResponse.ok(
        await reports.tasks(db, day or rt.business_day(clock), path, sign, state, prompt_version)
    )


@router.get("/runs/audit")
async def star_audit(
    day: date | None = None,
    action: str | None = None,
    operation_id: UUID | None = None,
    operator: int | None = None,
    page: int = Query(1, ge=1),
    actor=Depends(sec.access("audit.read")),
    db=Depends(get_db),
):
    return ApiResponse.ok(await reports.audit_rows(db, actor, day, action, operation_id, operator, page))


@router.post("/runs/inspect/{kind}/{trace}")
async def inspect_trace(
    kind: str, trace: UUID, body: dict, actor=Depends(sec.access("private.inspect")), db=Depends(get_db)
):
    if set(body) != {"reason"} or body["reason"] not in sec.REASONS:
        work.invalid()
    return ApiResponse.ok(await reports.debug(db, actor, kind, trace, body["reason"]))
