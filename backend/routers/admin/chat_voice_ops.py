"""聊天语音后台各读写动作单独鉴权，HTTP 缓存不保存记录。"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import and_, select

from backend.database import get_db
from backend.models import ConversationLog, ChatVoiceMessage
from backend.schemas.common import ApiResponse
from backend.services import chat_voice_records as records
from backend.services.chat_voice_permissions import gate


def private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(dependencies=[Depends(private)])


@router.get("/records")
async def listing(request: Request, page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
                  admin=gate("records"), db=Depends(get_db)):
    return ApiResponse.ok(await records.listing(db,request.query_params,admin.role,page,size))


@router.get("/records/{generation}")
async def detail(generation: str, admin=gate("records"), db=Depends(get_db)):
    return ApiResponse.ok(await records.detail(db,generation,admin.role))


@router.get("/unsubmitted")
async def unsubmitted(request: Request, admin=gate("conversation"), db=Depends(get_db)):
    return ApiResponse.ok(await records.unsubmitted(db,request.query_params))


@router.get("/sources/{uid}/{mid}")
async def source(uid: int, mid: int, admin=gate("conversation"), db=Depends(get_db)):
    # 原文只在明确查看时读取，音频访问仍需独立授权。
    q = select(ConversationLog.content).outerjoin(ChatVoiceMessage, and_(
        ChatVoiceMessage.user_id==uid, ChatVoiceMessage.conversation_id==ConversationLog.id,
        ChatVoiceMessage.role==ConversationLog.role)).where(ConversationLog.user_id==uid,ConversationLog.id==mid,
        (ConversationLog.message_type=="text") | ((ChatVoiceMessage.availability=="available") &
                                                 (ChatVoiceMessage.cleanup_status=="none")))
    text=await db.scalar(q)
    if text is None:
        raise HTTPException(404,"来源不可用")
    return ApiResponse.ok(dict(id=mid,content=text))
