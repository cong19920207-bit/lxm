"""聊天语音后台各读写动作单独鉴权，HTTP 缓存不保存记录。"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import and_, select

from backend.database import get_db
from backend.models import ConversationLog, ChatVoiceMessage
from backend.schemas.common import ApiResponse
from backend.services import chat_voice_records as records
from backend.services.chat_voice_permissions import gate
from backend.services import chat_voice_access as access
from backend.services import chat_voice_usage as usage, chat_voice_cleanup as cleanup
from backend.services import chat_voice_alerts as alerts, chat_voice_stats as stats
from backend.utils.admin_auth import get_current_admin


def private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(dependencies=[Depends(private)])


async def body(request):
    try:
        item=await request.json()
    except ValueError:
        return {}
    return item if isinstance(item,dict) else {}


async def applicant(admin=Depends(get_current_admin),db=Depends(get_db)):
    if admin.role!="super_admin":
        await access.denied(db,admin,"access","restricted",None)
    return admin


@router.get("/access")
async def grants(request: Request,admin=gate("preauthorization"),db=Depends(get_db)):
    return ApiResponse.ok(await access.panel(db,admin,request.query_params))


@router.post("/access")
async def change_grant(request: Request,admin=Depends(applicant),db=Depends(get_db)):
    return ApiResponse.ok(await access.change(db,admin,await body(request)))


@router.post("/access/issue")
async def issue(request: Request,admin=Depends(applicant),db=Depends(get_db)):
    return ApiResponse.ok(await access.issue(db,admin,await body(request),request))


@router.get("/access/read/{uid}/{mid}")
async def stream(uid: int,mid: int,request: Request,admin=Depends(applicant),db=Depends(get_db)):
    data,headers,status=await access.read(db,admin,uid,mid,request)
    return Response(data,media_type="audio/mpeg",status_code=status,headers=headers)


@router.get("/stats")
async def summary(request: Request,admin=gate("summary"),db=Depends(get_db)):
    return ApiResponse.ok(await stats.report(db,request.query_params,admin.role))


@router.get("/cleanup")
async def cleanup_jobs(request: Request,admin=gate("retry_cleanup"),db=Depends(get_db)):
    return ApiResponse.ok(await cleanup.panel(db,admin,request.query_params))


@router.post("/cleanup/retry")
async def retry(request: Request,admin=Depends(get_current_admin),db=Depends(get_db)):
    return ApiResponse.ok(await cleanup.retry(db,admin,await body(request)))


@router.get("/alerts")
async def alarms(request: Request,admin=gate("alarm"),db=Depends(get_db)):
    return ApiResponse.ok(await alerts.panel(db,request.query_params))


@router.post("/alerts")
async def handle(request: Request,admin=gate("alarm"),db=Depends(get_db)):
    return ApiResponse.ok(await alerts.review(db,admin,await body(request)))


@router.get("/usage")
async def costs(request: Request,page: int=Query(1,ge=1),size: int=Query(20,ge=1,le=100),
                admin=gate("summary"),db=Depends(get_db)):
    return ApiResponse.ok(await usage.report(db,request.query_params,admin.role,page,size))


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
