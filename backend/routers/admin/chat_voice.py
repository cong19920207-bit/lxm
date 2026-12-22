"""聊天语音后台。只读数据与可修改的草稿分别投影。"""
import re

from fastapi import APIRouter, Depends, Request, Response
from redis.exceptions import RedisError
from sqlalchemy.exc import OperationalError

from backend.constants import ADMIN_ERR_VOICE_CONFIG_CONFLICT
from backend.database import get_db
from backend.schemas.common import ApiResponse
from backend.services import chat_voice_admin as service
from backend.services import chat_voice_trials as trials
from backend.services.chat_voice_permissions import gate, WRITERS
from backend.utils.admin_auth import log_operation
from backend.routers.admin import chat_voice_ops

router = APIRouter()
router.include_router(chat_voice_ops.router)


def failure(exc):
    field = exc.field if re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.-]{0,90}", exc.field) else "config"
    return ApiResponse.fail(exc.code, f"{field} · {exc.message}", {"field": field})


async def payload(request):
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise service.Invalid("body", "请提交配置对象")
    return body


@router.get("/config")
async def config(admin=gate("summary"), db=Depends(get_db)):
    try:
        return ApiResponse.ok(await service.panel(db, admin.role in WRITERS, super_admin=admin.role=="super_admin"))
    except service.Invalid as exc:
        return failure(exc)


@router.post("/config/{action}")
async def update(action: str, request: Request, admin=gate("configuration"), db=Depends(get_db)):
    try:
        async with db.begin_nested():
            result = await service.change(db, admin, action, await payload(request))
        return ApiResponse.ok(result)
    except service.Invalid as exc:
        result = failure(exc)
        await log_operation(db, admin, "chat_voice", "reject", f"配置校验失败 {result.code} {result.data['field']}")
        return result
    except OperationalError as exc:
        if exc.orig.args[0] not in (1205, 1213):
            raise
        await db.rollback()
        return ApiResponse.fail(ADMIN_ERR_VOICE_CONFIG_CONFLICT)


@router.get("/service")
async def service_status(admin=gate("summary"), db=Depends(get_db)):
    try:
        return ApiResponse.ok(await trials.status(db, admin.role in WRITERS))
    except service.Invalid as exc:
        return failure(exc)


@router.post("/service/{kind}")
async def trial(kind: str, request: Request, response: Response,
                admin=gate("configuration"), db=Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        body = await payload(request)
        if kind == "review":
            return ApiResponse.ok(await trials.review(db, admin, body))
        return ApiResponse.ok(await trials.start(db, admin, kind, body))
    except RedisError:
        return failure(service.Invalid("id", "测试缓存异常，请核对记录，不要重复付费请求"))
    except service.Invalid as exc:
        return failure(exc)


@router.get("/service/trials/{trial_id}")
async def recover(trial_id: str, response: Response, admin=gate("configuration"), db=Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return ApiResponse.ok(await trials.replay(db, admin, trial_id))
    except RedisError:
        return failure(service.Invalid("id", "测试缓存暂不可用"))
    except service.Invalid as exc:
        return failure(exc)
