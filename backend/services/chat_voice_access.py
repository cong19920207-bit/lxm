"""独立的后台音频授权。凭证绑定当前登录、名单修订、环境和单条正式消息。"""
import asyncio
from backend.services import chat_voice_usage as meter
from datetime import datetime, timedelta
from hashlib import sha256
import json
import logging
import os
import secrets
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from backend.models import VoiceGrant as Grant, VoiceAudit as Audit, ChatVoiceMessage, User
from backend.models.admin_user import AdminUser
from backend.services.chat_voice_admin import environment
from backend.services.chat_voice_permissions import can_grant
from backend.services.chat_voice_records import dates, stamp
from backend.services.chat_voice_storage import (VoiceStorage, AccessDenied, StorageError, InvalidRange,
    _ref, authorized_message, byte_interval, PRIVATE_HEADERS)
from backend.utils.admin_auth import log_operation

logger=logging.getLogger(__name__)
REASONS=("用户反馈核查","音频故障复核","授权范围调整","违规风险复核","撤销访问","安全复核")
TTL=120


def active(row):
    return row and row.is_active and not row.is_locked and row.role=="super_admin"


def digest(value):
    return sha256(value.encode()).digest()


async def operators(db):
    return list(await db.scalars(select(AdminUser).where(AdminUser.role=="super_admin",
        AdminUser.is_active.is_(True),AdminUser.is_locked.is_(False)).order_by(AdminUser.id)
        .with_for_update().execution_options(populate_existing=True)))


async def audit(db,actor,action,ref,reason,result,**evidence):
    event=Audit(id=str(uuid4()),environment=environment(),at=evidence.pop("at",None) or datetime.utcnow(),
                actor=actor.id,action=action,object_ref=ref,reason=reason,result=result,**evidence)
    db.add(event)
    await log_operation(db,actor,"chat_voice_access",action,
                        f"{event.environment} {ref} {result} {reason} {event.revision or '-'}")
    await db.flush()
    return event


async def save(db,*args,**kwargs):
    try:
        event=await audit(db,*args,**kwargs)
        await db.commit()
        return event
    except Exception:
        await db.rollback()
        logger.error("chat_voice_access audit_unavailable")
        raise HTTPException(503,"审计不可用，已停止签发与读取") from None


async def denied(db,actor,action,ref,reason,result="denied",status=403):
    await save(db,actor,action,ref,reason if reason in REASONS else "未提供有效事由",result)
    raise HTTPException(status,"本次请求未获授权或已失效",headers=PRIVATE_HEADERS)


async def repair(db):
    """仅补记已落库的撤权事实，无论结果如何均不改变名单状态。"""
    items=list(await db.scalars(select(Grant).where(Grant.environment==environment(),
        Grant.pending_audit.is_(True)).with_for_update()))
    for item in items:
        actor=SimpleNamespace(id=item.revoked_by,username="admin-"+str(item.revoked_by))
        await audit(db,actor,"revoke","admin-"+str(item.admin_id),item.revoke_reason,"revoked",
                    revision=item.revision,at=item.revoked_at)
        item.pending_audit=False
    await db.commit()


async def preset(db):
    """仅供部署方显式运行。不能从页面传参，已经有过名单记录时不再预置。"""
    value=json.loads(os.environ.get("CHAT_VOICE_ADMIN_BOOTSTRAP","{}"))
    admins=await operators(db)
    env=environment()
    if (not isinstance(value,dict) or set(value)!={"environment","admin_id","reason"} or
        value["environment"]!=env or env=="unconfigured" or len(admins)!=1 or
        type(value["admin_id"]) is not int or admins[0].id!=value["admin_id"] or value["reason"] not in REASONS or
        await db.scalar(select(Grant.admin_id).where(Grant.environment==env).limit(1)) is not None):
        raise ValueError("预置依据无效或已有名单历史")
    target=admins[0].id
    rev=str(uuid4())
    db.add(Grant(environment=env,admin_id=target,revision=rev,granted_by=0,granted_at=datetime.utcnow(),reason=value["reason"]))
    await save(db,SimpleNamespace(id=0,username="controlled-config"),"preset","admin-"+str(target),
               value["reason"],"granted",revision=rev)


async def change(db,admin,body):
    env=environment()
    target=body.get("admin_id")
    ref="admin-"+str(target) if type(target) is int and 0<target<2**31 else "invalid"
    reason=body.get("reason")
    admins={x.id:x for x in await operators(db)}
    actor=admins.get(admin.id)
    revoke=body.get("action")=="revoke"
    if (not actor or ref=="invalid" or env=="unconfigured" or body.get("environment")!=env or
        set(body)!={"admin_id","reason","environment","action"} or body.get("action") not in ("grant","revoke")
        or reason not in REASONS or (not revoke and (target not in admins or not can_grant(actor,admins[target])))):
        await denied(db,admin,"change",ref,reason)
    current=await db.get(Grant,(env,target),with_for_update=True)
    if revoke:
        if not current or current.revoked_at:
            return await denied(db,actor,"revoke",ref,reason)
        current.revoked_at,current.revoked_by,current.revoke_reason=datetime.utcnow(),actor.id,reason
        current.pending_audit=True
        await db.commit()
        try:
            await repair(db)
        except Exception:
            await db.rollback()
            logger.error("chat_voice_access revoke_pending")
            return {"result":"revoked","audit_pending":True}
        return {"result":"revoked","audit_pending":False}
    if current and (current.pending_audit or not current.revoked_at):
        return await denied(db,actor,"grant",ref,reason)
    if not current:
        current=Grant(environment=env,admin_id=target)
        db.add(current)
    current.revision=str(uuid4())
    current.granted_by,current.granted_at,current.reason=actor.id,datetime.utcnow(),reason
    current.revoked_at=current.revoked_by=current.revoke_reason=None
    await save(db,actor,"grant",ref,reason,"granted",revision=current.revision)
    return {"result":"granted"}


async def panel(db,admin,params):
    env=environment()
    admins={x.id:x.username for x in await db.scalars(select(AdminUser).where(AdminUser.role=="super_admin",
        AdminUser.is_active.is_(True),AdminUser.is_locked.is_(False)))}
    rows=list(await db.scalars(select(Grant).where(Grant.environment==env)))
    grants={g.admin_id:g for g in rows}
    accounts=[]
    for uid in sorted(set(admins)|set(grants)):
        g=grants.get(uid)
        accounts.append(dict(id=uid,name=admins.get(uid,"已停用或角色变更"),enabled=uid in admins,
            listed=bool(g and not g.revoked_at),by=g.granted_by if g else None,reason=g.reason if g else None,
            granted=stamp(g.granted_at) if g else None,revoked=stamp(g.revoked_at) if g else None,
            pending=bool(g and g.pending_audit)))
    q=select(Audit).where(Audit.environment==env)
    for k in ("actor","object_ref","action","result","environment"):
        if params.get(k):
            q=q.where(getattr(Audit,k)==params[k])
    start,end=dates(params)
    if start:q=q.where(Audit.at>=start)
    if end:q=q.where(Audit.at<end)
    events=[dict(id=e.id,actor=e.actor,at=stamp(e.at),object_ref=e.object_ref,action=e.action,
                 result=e.result,reason=e.reason,environment=e.environment) for e in
            await db.scalars(q.order_by(Audit.at.desc()).limit(200))]
    return dict(environment=env,accounts=accounts,actor=admin.id,events=events,reasons=REASONS)


async def authorized(db,admin,uid,mid,revision=None):
    actor=await db.get(AdminUser,admin.id,with_for_update=True,populate_existing=True)
    grant=await db.get(Grant,(environment(),admin.id),with_for_update=True,populate_existing=True)
    if (not active(actor) or not grant or grant.revoked_at or environment()=="unconfigured" or
        revision and grant.revision!=revision):
        raise AccessDenied()
    audio=await db.scalar(select(ChatVoiceMessage.audio_id).where(ChatVoiceMessage.conversation_id==mid,
        ChatVoiceMessage.user_id==uid))
    async def owner(db,user_id,message_id):
        return await db.scalar(select(User.id).where(User.id==user_id,User.is_banned.is_(False)))==user_id
    row=await authorized_message(db,uid,audio,owner,lock=True)
    if row.conversation_id!=mid or not row.object_key.startswith("chat-voice/"+environment()+"/"):
        raise AccessDenied()
    return _ref(row),grant.revision,actor.token_version


async def issue(db,admin,body,request):
    uid,mid=body.get("user"),body.get("message")
    reason=body.get("reason")
    ref="message-"+str(mid) if type(mid) is int and 0<mid<2**31 else "invalid"
    if (set(body)!={"user","message","environment","reason"} or body.get("environment")!=environment()
        or reason not in REASONS or type(uid) is not int or not 0<uid<2**31 or ref=="invalid"):
        return await denied(db,admin,"issue",ref,reason)
    try:
        file,rev,version=await authorized(db,admin,uid,mid)
    except AccessDenied:
        return await denied(db,admin,"issue",ref,reason)
    token=secrets.token_urlsafe(32)
    await save(db,admin,"issue",ref,reason,"issued",revision=rev,
        ticket_digest=digest(token),session_digest=digest(request.headers["authorization"]+str(version)+file.audio_id),
        expires_at=datetime.utcnow()+timedelta(seconds=TTL))
    return dict(ticket=token,expires_in=TTL)


async def read(db,admin,uid,mid,request):
    token=request.headers.get("x-chat-admin-ticket","")
    ref="message-"+str(mid) if 0<mid<2**31 else "invalid"
    reason="未取得授权"
    async def check():
        event=await db.scalar(select(Audit).where(Audit.environment==environment(),
            Audit.ticket_digest==digest(token),Audit.actor==admin.id,Audit.object_ref==ref,
            Audit.result=="issued",Audit.expires_at>datetime.utcnow()).execution_options(populate_existing=True))
        if not event:
            raise AccessDenied()
        file,rev,version=await authorized(db,admin,uid,mid,event.revision)
        if event.session_digest!=digest(request.headers["authorization"]+str(version)+file.audio_id):
            raise AccessDenied()
        return file,rev,event.reason
    try:
        file,rev,reason=await check()
        part=byte_interval(request.headers.get("range"),file.byte_size) if request.headers.get("range") else None
        await db.commit()
        storage=VoiceStorage.configured(environment())
        data=await meter.storage_io(db,storage,"read",file,file,part,playback=True)
        if await check()!=(file,rev,reason):
            raise AccessDenied()
    except (AccessDenied,StorageError,InvalidRange) as exc:
        status=416 if isinstance(exc,InvalidRange) else 503 if isinstance(exc,StorageError) else 403
        return await denied(db,admin,"read",ref,reason,"read_failed",status)
    event=await save(db,admin,"read",ref,reason,"read",revision=rev)
    if not event or event.result!="read":
        from backend.services.chat_voice_alerts import signal
        signal("unaudited",ref)
        raise HTTPException(503,"无法核对审计")
    headers={**PRIVATE_HEADERS,"Accept-Ranges":"bytes","Content-Disposition":"inline"}
    if part:
        headers["Content-Range"]=f"bytes {part[0]}-{part[1]}/{file.byte_size}"
    return data,headers,206 if part else 200


if __name__=="__main__":
    from backend.database import async_session_maker
    async def bootstrap():
        async with async_session_maker() as db:
            await preset(db)
    asyncio.run(bootstrap())
