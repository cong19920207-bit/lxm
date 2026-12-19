"""本人读取正式语音。票据只经请求头传递，不暴露对象地址。"""
from datetime import datetime
import os

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.routing import APIRoute
from sqlalchemy import select

from backend.database import async_session_maker
from backend.models import ConversationLog, User
from backend.schemas.common import ApiResponse
from backend.services.chat_voice_admin import environment, verification
from backend.services.chat_voice_capabilities import (
    ChatContext, browser_terminal, decide, load_published,
)
from backend.services.memory_business_guard import guard_business_write
from backend.services import chat_lifecycle as life, chat_voice_timing as timing
from backend.services.chat_voice_storage import (
    AccessDenied, AudioRevoked, InvalidRange, PRIVATE_HEADERS, StorageError, TicketExpired,
    VoiceAccess, VoiceStorage, authorized_message,
)
from backend.utils.auth_middleware import get_current_user


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def private(request):
            try:
                response = await handle(request)
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), **PRIVATE_HEADERS}
                raise
            except TicketExpired:
                raise HTTPException(403, "请刷新播放凭据", headers=PRIVATE_HEADERS) from None
            except AudioRevoked:
                raise HTTPException(410, "语音已失效", headers=PRIVATE_HEADERS) from None
            except InvalidRange as exc:
                return Response(status_code=416, headers={
                    **PRIVATE_HEADERS, "Content-Range": f"bytes */{exc.size}",
                })
            except AccessDenied:
                raise HTTPException(404, "语音不可用", headers=PRIVATE_HEADERS) from None
            except StorageError:
                raise HTTPException(503, "暂时无法播放", headers=PRIVATE_HEADERS) from None
            response.headers.update(PRIVATE_HEADERS)
            return response
        return private


router = APIRouter(prefix="/api/chat/voice", route_class=PrivateRoute)


async def _authorized(db, user_id, message_id):
    return await db.scalar(select(User.id).join(ConversationLog, ConversationLog.user_id == User.id)
                           .where(User.id == user_id, User.is_banned.is_(False),
                                  ConversationLog.id == message_id)) == user_id


def _access():
    key = os.getenv("CHAT_VOICE_PLAYBACK_SECRET", "").encode()
    if len(key) < 32:
        raise StorageError("playback_unavailable")
    return VoiceAccess(async_session_maker, VoiceStorage.configured(environment()), key, _authorized)


@router.get("/capabilities")
async def capabilities(request: Request, user_id: int = Depends(get_current_user)):
    terminal = browser_terminal(request.headers.get("user-agent", ""))
    published = await load_published(environment(), async_session_maker)
    result = dict(version=1, config_version=published.version, terminal=terminal,
                  can_record=False, can_reply=False, min_seconds=1, max_seconds=60,
                  protocol="chat.voice.v1", format="pcm_s16le", rate=16000, channels=1)
    if terminal is None:
        return ApiResponse.ok(result)
    async with async_session_maker() as db:
        if not await db.scalar(select(User.id).where(User.id == user_id, User.is_banned.is_(False))):
            raise HTTPException(401, "账号不可用")
        proof = await verification(db, published, terminal)
    # 此处只查询服务端开放范围，设备、说明和麦克风条件须在建立草稿时重新核实。
    context = ChatContext(user_id, terminal, h5_chat=True, can_record=True, can_play=True,
                          notice_accepted=True, mic_authorized=True)
    scope = decide(published, context, proof)
    if scope.can_record or scope.can_reply:
        try:
            _access()
        except StorageError:
            return ApiResponse.ok(result)
        result.update(can_record=scope.can_record, can_reply=scope.can_reply)
    return ApiResponse.ok(result)


@router.post("/timing")
async def observe(event: timing.Observation | timing.Play | timing.Calibrate, request: Request,
                  user_id: int = Depends(get_current_user)):
    """与受理、用量和读听状态独立。响应中不返回任何聊天数据。"""
    async with async_session_maker.begin() as db:
        if isinstance(event, timing.Calibrate):
            return ApiResponse.ok({"sampled_at": life.iso(await life.db_now(db))})
        await guard_business_write(db)
        if isinstance(event, timing.Play):
            saved = await timing.save_play(db, user_id, event)
        else:
            terminal = browser_terminal(request.headers.get("user-agent", ""))
            saved = await timing.save_reply(db, user_id, event, terminal)
        if not saved:
            raise HTTPException(404, "未找到匹配的消息")
    return ApiResponse.ok({"observed": True})


@router.get("/{audio_id}/play")
async def play(audio_id: str, user_id: int = Depends(get_current_user)):
    ticket = await _access().issue(user_id, audio_id)
    return ApiResponse.ok({"url": f"/api/chat/voice/{audio_id}/audio", "ticket": ticket, "expires_in": 300})


@router.get("/{audio_id}/audio", response_class=Response)
async def audio(audio_id: str, user_id: int = Depends(get_current_user),
                ticket: str = Header("", alias="X-Chat-Voice-Ticket"),
                byte_range: str | None = Header(None, alias="Range")):
    part = await _access().read(user_id, ticket, expected_id=audio_id, byte_range=byte_range)
    return Response(content=part.data, status_code=part.status, headers=part.headers)


@router.get("/{audio_id}/transcript")
async def transcript(audio_id: str, user_id: int = Depends(get_current_user)):
    async with async_session_maker.begin() as db:
        row = await authorized_message(db, user_id, audio_id, _authorized, lock=True)
        content = await db.scalar(select(ConversationLog.content).where(
            ConversationLog.user_id == user_id, ConversationLog.id == row.conversation_id))
        if not content or not content.strip():
            raise AccessDenied()
        return ApiResponse.ok({"id": row.audio_id, "content": content,
                               "label": "语音识别结果" if row.role == "user" else None})


@router.post("/{audio_id}/listened")
async def listened(audio_id: str, user_id: int = Depends(get_current_user)):
    """客户端首次真正出声后确认，已读仍由逐条可见回执控制。"""
    async with async_session_maker.begin() as db:
        await guard_business_write(db)
        row = await authorized_message(db, user_id, audio_id, _authorized, lock=True)
        if row.role != "assistant":
            raise AccessDenied()
        if row.heard_at is None:
            row.heard_at = datetime.utcnow()
    return ApiResponse.ok({"id": audio_id, "is_listened": True})


@router.post("/{audio_id}/transcript-viewed")
async def transcript_viewed(audio_id: str, user_id: int = Depends(get_current_user)):
    """明确操作并成功显示后才确认。单纯拉取原文不计使用效果。"""
    async with async_session_maker.begin() as db:
        await guard_business_write(db)
        row = await authorized_message(db, user_id, audio_id, _authorized, lock=True)
        content = await db.scalar(select(ConversationLog.content).where(
            ConversationLog.user_id == user_id, ConversationLog.id == row.conversation_id))
        if not content or not content.strip():
            raise AccessDenied()
        if row.transcript_viewed_at is None:
            row.transcript_viewed_at = datetime.utcnow()
    return ApiResponse.ok({"id": audio_id, "viewed": True})
