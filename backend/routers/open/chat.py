# -*- coding: utf-8 -*-
# Open API v1 对话路由

from fastapi import APIRouter, Depends, Query, Header, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database import get_db
from backend.routers.chat import _execute_llm_bundle
from backend.routers.chat_unread import inbox_router
from backend.schemas.common import ApiResponse
from backend.schemas import open_chat as wire
from backend.schemas.open_response import OPEN_ERRORS, DetailError, result
from backend.services.open_chat_service import open_get_timeline, open_resend, open_send
from backend.utils.open_api_auth import get_current_user_by_api_key

def _private_response(response: Response):
    response.headers["Cache-Control"]="no-store"


router = APIRouter(responses=OPEN_ERRORS, prefix="/api/open/v1/chat", tags=["open-chat"],
                   dependencies=[Depends(_private_response)])
router.include_router(inbox_router(get_current_user_by_api_key))


@router.post("/send", responses=result(wire.ChatRound | wire.SubmissionStatus, "发送消息，10110 时按原请求核实状态"))
async def open_chat_send(
    req: wire.OpenChatSendRequest,
    idempotency_key: str | None = Header(None,max_length=64),
    user_id: int = Depends(get_current_user_by_api_key),
    db: AsyncSession = Depends(get_db),
):
    return await open_send(user_id, db, req.content, _execute_llm_bundle, idempotency_key)


@router.post("/resend", responses=result(wire.ChatRound | wire.SubmissionStatus, "重发符合条件的消息，10110 时核实原请求"))
async def open_chat_resend(
    idempotency_key: str | None = Header(None,max_length=128),
    user_id: int = Depends(get_current_user_by_api_key),
    db: AsyncSession = Depends(get_db),
):
    return await open_resend(user_id, db, _execute_llm_bundle,idempotency_key)


@router.get("/timeline", responses=result(wire.TimelinePage, "按序号翻页，仅含用户、普通回复及主动消息"))
async def open_chat_timeline(
    response: Response,
    cursor: int | None = Query(None, description="游标 sort_seq"),
    limit: int = Query(20, ge=1, le=50),
    user_id: int = Depends(get_current_user_by_api_key),
    db: AsyncSession = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    data = await open_get_timeline(user_id, db, cursor=cursor, limit=limit)
    return ApiResponse.ok(data=data)


@router.get("/submissions/{operation}/{request_id}", responses={
    **result(wire.SubmissionStatus, "按 send 或 resend 和 b64. 编码的请求标识核实状态"),
    422: {"model": DetailError, "description": "操作类型或请求标识编码无效"},
})
async def open_submission_status(operation:str,request_id:str,user_id:int=Depends(get_current_user_by_api_key),db:AsyncSession=Depends(get_db)):
    from backend.services.chat_lifecycle import decode_request_id,read_status
    try:raw=decode_request_id(operation,request_id)
    except ValueError:raise HTTPException(422,"invalid_submission_identity") from None
    return ApiResponse.ok(data=await read_status(db,user_id,operation,raw))
