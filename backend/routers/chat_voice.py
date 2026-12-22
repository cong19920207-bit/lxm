"""H5 录音草稿。仅对已登录的本人签发短期上传票据。"""
import os
import re
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field

from backend.database import async_session_maker, get_db
from backend.schemas.common import ApiResponse
from backend.services import chat_voice_drafts as drafts
from backend.services.chat_voice_capabilities import Terminal, browser_terminal
from backend.services.realtime_voice_gateway_service import check_socket_origin
from backend.services.realtime_voice_ticket_service import TicketError
from backend.utils.auth_middleware import get_current_user

router = APIRouter(prefix="/api/chat/voice/drafts")


class Begin(BaseModel):
    model_config = ConfigDict(extra="forbid",strict=True)
    client_message_id: str = Field(min_length=1,max_length=64)
    terminal: Terminal
    can_record: bool
    mic_authorized: bool
    notice_accepted: bool
    pressed: bool


@router.post("")
async def create_draft(body: Begin, request: Request, response: Response, user_id: int=Depends(get_current_user), db=Depends(get_db)):
    response.headers["Cache-Control"]="private, no-store"
    if (os.getenv("CHAT_VOICE_ENV") == "production"
            and browser_terminal(request.headers.get("user-agent", "")) != body.terminal):
        return ApiResponse.fail(10110,"当前无法录音")
    try:
        return ApiResponse.ok(await drafts.create(db,user_id,body,sessions=async_session_maker))
    except drafts.DraftError as exc:
        if str(exc)=="rate_limited":
            return ApiResponse.fail(10103)
        return ApiResponse.fail(10110,"当前无法录音")


@router.post("/{draft_id}/retry")
async def retry_draft(draft_id: UUID, response: Response, user_id: int=Depends(get_current_user), db=Depends(get_db)):
    response.headers["Cache-Control"]="private, no-store"
    try:
        return ApiResponse.ok(await drafts.retry_upload(db,user_id,str(draft_id)))
    except drafts.DraftError:
        return ApiResponse.fail(10110,"草稿不能重传")


@router.get("/{draft_id}")
async def get_draft(draft_id: UUID, response: Response, user_id: int=Depends(get_current_user), db=Depends(get_db)):
    response.headers["Cache-Control"]="private, no-store"
    try:
        return ApiResponse.ok(drafts.status(await drafts.owned(db,user_id,str(draft_id))))
    except drafts.DraftError:
        raise HTTPException(404,"草稿不存在") from None


@router.delete("/{draft_id}")
async def remove_draft(draft_id: UUID, response: Response, user_id: int=Depends(get_current_user)):
    response.headers["Cache-Control"]="private, no-store"
    try:
        return ApiResponse.ok(await drafts.cancel(async_session_maker,user_id,str(draft_id)))
    except drafts.DraftError:
        raise HTTPException(404,"草稿不存在") from None


@router.websocket("/{draft_id}/stream")
async def upload(socket: WebSocket, draft_id: UUID):
    did=str(draft_id)
    try:
        origins={x.strip() for x in os.getenv("VOICE_ALLOWED_ORIGINS","").split(",") if x.strip()}
        check_socket_origin(socket,origins,os.getenv("VOICE_ALLOW_INSECURE_LOCAL")=="1")
        protocols=socket.headers.getlist("sec-websocket-protocol")
        match=re.fullmatch(r"chat.voice.v1,\s*ticket\.([1-9]\d{0,9})\.([A-Za-z0-9_-]{43})",
                           protocols[0]) if len(protocols)==1 else None
        if not match:
            raise drafts.DraftError("protocol")
        uid=int(match[1])
        resource=await drafts.consume(async_session_maker,uid,did,match[2])
        storage=drafts.VoiceStorage.configured(resource.environment)
    except (drafts.DraftError, drafts.StorageError, TicketError):
        await socket.close(code=1008)
        return
    await socket.accept(subprotocol="chat.voice.v1")
    try:
        result=await drafts.Upload(async_session_maker,uid,did,drafts.StreamingASR(resource),storage).receive(socket)
        if socket.client_state.name=="CONNECTED":
            await socket.send_json(result)
            await socket.close()
    except WebSocketDisconnect:
        return
