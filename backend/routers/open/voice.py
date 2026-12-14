"""Key-authenticated call control and ticket-authenticated audio for Open v1."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database import get_db
from backend.models.realtime_voice import VoiceCall
from backend.routers import realtime_voice as voice
from backend.routers.pet import private_response
from backend.schemas import open_voice as wire
from backend.schemas.common import ApiResponse
from backend.schemas.open_response import OPEN_ERRORS, DetailError, OpenResult
from backend.services.realtime_voice_card_service import call_card_scope, read_call_cards
from backend.services.realtime_voice_create_service import VoiceCreateService, VoicePreflightError
from backend.utils.open_api_auth import get_current_user_by_api_key

router = APIRouter(prefix="/api/open/v1/voice", tags=["open-voice"], responses=OPEN_ERRORS)
Database = Annotated[AsyncSession, Depends(get_db)]


async def account(response: Response, db: Database, user_id: int = Depends(get_current_user_by_api_key)):
    private_response(response)
    # The auth dependency commits last_used_at itself. Do not carry its MySQL
    # read snapshot into a dial, cancellation or reconnect racing a live call.
    if db.in_transaction():
        await db.rollback()
    return user_id


Account = Annotated[int, Depends(account)]


async def account_call(call_id: UUID, user_id: Account, db: Database):
    row = await voice.owned_call(db, user_id, call_id)
    if row.deleted_at is not None or row.deletion_fence_at is not None or row.cleared_run_id is not None:
        raise HTTPException(404, "通话不存在")
    return row


OwnedCall = Annotated[VoiceCall, Depends(account_call)]
NOT_FOUND = {404: {"model": DetailError, "description": "通话不存在或不可见"}}
BLOCKED = OpenResult[wire.CallBlocked]


class OpenCreateCall(voice.CreateRequest):
    # Preserve the canonical payload used to replay the same dial across clients.
    source: Literal["home"] = "home"
    device_id: str = Field(description="本机固定的标准小写 UUID，重连须使用原值。")
    browser_supported: bool = Field(description="客户端支持双向 PCM 音频和 WebSocket。")
    microphone_granted: bool = Field(description="本次拨打已取得麦克风权限。")


class OpenReconnect(voice.ReconnectRequest):
    device_id: str = Field(pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")


@router.get("/quota", response_model=OpenResult[wire.VoiceQuota],
            response_description="查询本账号剩余通话秒数")
async def voice_quota(user_id: Account, db: Database):
    return ApiResponse.ok(await voice.read_quota(db, user_id))


@router.post("/calls", response_model=OpenResult[wire.CreatedCall],
             response_description="发起通话，返回通话状态与首连票据", responses={
                 401: {"model": DetailError | BLOCKED, "description": "凭证不可用或账号不存在"},
                 403: {"model": BLOCKED, "description": "账号已禁用"},
                 409: {"model": BLOCKED, "description": "预检未通过、幂等键冲突或重试过期且原结果无法核实"},
                 422: {"model": wire.InvalidCallRequest | BLOCKED, "description": "参数或幂等键无效"},
                 503: {"model": BLOCKED, "description": "系统维护中或暂时无法拨打"},
             })
async def create_voice_call(
    body: OpenCreateCall, user_id: Account, db: Database,
    idempotency_key: str = Header(..., alias="Idempotency-Key", max_length=64, description="每次新拨打使用新的小写 UUID"),
    service: VoiceCreateService = Depends(voice.get_create_service),
):
    """首次拨打建议携带 dial_started_at_ms，24 小时内仅以同一键和完整原请求体核实。
    无编号且期满后停发。收到 idempotency_window_expired 时原结果未知，不得去掉时间重新提交。
    取得票据后用 WSS 连接 /api/open/v1/voice/calls/{call_id}/stream。
    依次提供子协议 voice.v1、ticket.<call_ticket>、device.<device_id>。禁止通过 URL 传票据或 Key。
    """
    try:
        data = await service.create(db, user_id=user_id, idempotency_key=idempotency_key, payload=body.dial_payload())
    except VoicePreflightError as exc:
        response = JSONResponse(status_code=exc.status, content={
            "code": exc.status, "message": "当前无法发起通话", "data": {"block_reason": exc.reason},
        })
        private_response(response)
        return response
    return ApiResponse.ok(data)


@router.get("/calls", response_model=OpenResult[wire.CallPage],
            response_description="按时间线序号倒序查询本人已结束和未接通话卡片")
async def voice_calls(
    user_id: Account, db: Database,
    cursor: wire.CallCursor | None = Query(None, description="上一页的 next_cursor 原始十进制字符串，范围 1–9223372036854775807，首屏省略"),
    limit: int = Query(20, ge=1, le=50),
):
    """仅返回可见卡片。摘要未就绪或已过期时为 null。原聊天时间线保持不变。"""
    scope = call_card_scope(user_id)
    if cursor is not None:
        scope &= VoiceCall.sort_seq < int(cursor)
    cards = await read_call_cards(db, scope, VoiceCall.sort_seq.desc(), limit + 1)
    items = [{**item, "sort_seq": str(item["sort_seq"])} for item in cards[:limit]]
    has_more = len(cards) > limit
    return ApiResponse.ok({
        "items": items, "has_more": has_more,
        "next_cursor": items[-1]["sort_seq"] if has_more else None,
    })


@router.get("/calls/{call_id}", response_model=OpenResult[wire.CallStatus],
            response_description="查询本人通话状态、时长和结束提示", responses=NOT_FOUND)
async def voice_call_status(call: OwnedCall, db: Database):
    return ApiResponse.ok(await voice.present_call(db, call))


@router.post("/calls/{call_id}/end", response_model=OpenResult[wire.CallEnd],
             response_description="挂断通话或仅取消尚未接通的拨打", responses={
                 **NOT_FOUND, 409: {"model": DetailError, "description": "已接通或状态已变化，请重新查询"},
             })
async def end_voice_call(call: OwnedCall, db: Database, only_if_unconnected: bool = False):
    """仅取消拨号时传 only_if_unconnected=true。cleanup_pending 为真时需要再次核实清理结果。"""
    return ApiResponse.ok(await voice.end_owned_call(db, call, only_if_unconnected))


@router.post("/calls/{call_id}/reconnect", response_model=OpenResult[wire.ReconnectTicket],
             response_description="为原设备签发本次通话的单次重连票据", responses={
                 **NOT_FOUND,
                 403: {"model": DetailError, "description": "账号已禁用"},
                 409: {"model": DetailError, "description": "通话或原设备不满足重连条件"},
             })
async def reconnect_voice_call(body: OpenReconnect, call: OwnedCall):
    """使用新票据连接 WSS /api/open/v1/voice/calls/{call_id}/reconnect-stream，子协议与首连相同。"""
    return ApiResponse.ok(await voice.issue_reconnect(call, body.device_id))


# Only HTTP issues tickets. Both WebSocket paths use the same single-use
# verifier, TLS/Origin checks, lease and live owner as the H5 transport.
router.add_api_websocket_route("/calls/{call_id}/stream", voice.stream, name="open_voice_stream")
router.add_api_websocket_route("/calls/{call_id}/reconnect-stream", voice.reconnect_stream, name="open_voice_reconnect_stream")
