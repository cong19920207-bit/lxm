"""已撤权对象清理。只从原始来源重建定位，页面没有新建、改范围或恢复授权的操作。"""
import asyncio
from dataclasses import asdict
from datetime import datetime, timedelta
from hashlib import sha256
import json
import logging
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import String, cast, func, or_, select
from backend.models import (ChatGroupAttempt as Attempt, ChatVoiceMessage as Audio, ChatSendIntent as Intent,
                            ConversationLog, VoiceCleanup as Job, VoiceDraft)
from backend.models.chat_lifecycle import ChatGeneration as Gen
from backend.services import chat_voice_drafts as drafts, chat_voice_usage as meter
from backend.services.chat_voice_admin import environment
from backend.services.chat_voice_permissions import can_retry_cleanup
from backend.services.chat_voice_storage import StoredAudio, StorageError, VoiceStorage, _ref, AccessDenied
from backend.services.memory_business_guard import guard_business_write
from backend.utils.admin_auth import log_operation

log=logging.getLogger(__name__)
REASONS=("存储已恢复","引用已核实","复核删除回执")
SETTLED={"failed","success","superseded"}


class Unconfirmed(Exception):
    pass


def asset(item):
    try:
        return StoredAudio(**{k:item[k] for k in ("audio_id","object_key","role","sha256","byte_size")})
    except (TypeError,KeyError):
        raise Unconfirmed("invalid_asset") from None


def signature(job,ref):
    data=[job.id,job.environment,job.owner,job.kind,job.subject,job.position,job.audio,job.trigger,
          job.reset_id,asdict(ref)]
    return sha256(json.dumps(data,sort_keys=True,separators=(",",":")).encode()).digest()


async def register(db,env,owner,kind,subject,ref,trigger,*,position=0,run=None,due=None):
    prior=await db.scalar(select(Job).where(Job.audio==ref.audio_id).with_for_update().execution_options(populate_existing=True))
    if prior:
        if (prior.environment,prior.owner,prior.kind,prior.subject,prior.position)!=(env,owner,kind,str(subject),position):
            raise Unconfirmed("scope_changed")
        if prior.authority!=signature(prior,ref) or prior.invalidated or prior.status=="deleted":
            raise Unconfirmed("authorization_invalid")
        if run and not prior.reset_id:
            prior.reset_id=run
            prior.authority=signature(prior,ref)
        if run!=prior.reset_id:
            raise Unconfirmed("scope_changed")
        return prior
    now=datetime.utcnow()
    job=Job(id=str(uuid4()),environment=env,owner=owner,kind=kind,subject=str(subject),position=position,
            audio=ref.audio_id,trigger=trigger,reset_id=run,due=due or now,state_at=now)
    job.authority=signature(job,ref)
    db.add(job)
    await db.flush()
    return job


async def register_message(db,row,*,run=None):
    if row.availability!="revoked" or row.cleanup_status not in ("pending","failed"):
        raise Unconfirmed("not_revoked")
    parts=row.object_key.split("/")
    if len(parts)<3 or parts[0]!="chat-voice":
        raise Unconfirmed("scope_changed")
    return await register(db,parts[1],row.user_id,"message",row.conversation_id,_ref(row),
                          "reset" if run else "conversation",run=run)


async def register_draft(db,row,*,run=None):
    if row.state not in drafts.TERMINAL or row.bound_message_id or not row.object_key:
        raise Unconfirmed("not_revoked")
    intent=await db.scalar(select(Intent).where(Intent.draft_id==row.draft_id).with_for_update())
    if intent and (intent.accepted_generation_id or intent.conversation_id or intent.user_id!=row.user_id):
        raise Unconfirmed("reference_active")
    trigger="abandoned" if intent and intent.abandoned_at else row.state
    return await register(db,row.environment,row.user_id,"draft",row.draft_id,drafts.media(row),trigger,run=run)


async def queue_assets(db,attempt,gen,*,run=None):
    syn=(attempt.delivery or {}).get("synthesis",{})
    if not syn.get("assets"):
        return []
    if (not gen or gen.user_id!=attempt.user_id or gen.state not in SETTLED
            or gen.phase in ("commit_prepared","commit_unknown","reconcile_exhausted")):
        raise Unconfirmed("commit_unknown")
    if gen.state=="success" and (not gen.commit_marker or not gen.round_id or not (attempt.delivery or {}).get("final")):
        raise Unconfirmed("commit_unknown")
    jobs=[]
    for position,info in syn["assets"].items():
        if not position.isdecimal() or info.get("state") not in ("cleanup_pending","unbound"):
            raise Unconfirmed("invalid_asset")
        ref=asset(info)
        env=environment()
        if ref.role!="assistant" or not ref.object_key.startswith("chat-voice/"+env+"/"):
            raise Unconfirmed("scope_changed")
        # 已发 PUT 的后台线程可能比作废决定更迟结束。S15 已核实外部请求全部结算。
        due=None if run else (gen.terminal_at or gen.deadline_at)+timedelta(minutes=2)
        jobs.append(await register(db,env,attempt.user_id,"orphan",attempt.generation_id,ref,"unreferenced",
                                   position=int(position),run=run,due=due))
    return jobs


async def verify(db,job,env,run):
    if job.invalidated or job.environment!=env or env=="unconfigured" or job.reset_id!=run:
        raise Unconfirmed("authorization_invalid")
    if job.kind=="message":
        source=await db.get(Audio,job.audio,with_for_update=True,populate_existing=True)
        if (not source or source.user_id!=job.owner or str(source.conversation_id)!=job.subject or
                source.availability!="revoked" or source.cleanup_status not in ("pending","failed")):
            raise Unconfirmed("reference_active")
        ref=_ref(source)
        m=await db.get(ConversationLog,source.conversation_id,with_for_update=True)
        if not m or m.user_id!=job.owner or m.role!=source.role or m.message_type!="voice":
            raise Unconfirmed("reference_unknown")
    elif job.kind=="draft":
        source=await db.get(VoiceDraft,job.subject,with_for_update=True,populate_existing=True)
        if (not source or source.user_id!=job.owner or source.environment!=env or
                source.state not in drafts.TERMINAL or source.bound_message_id or not source.object_key):
            raise Unconfirmed("reference_active")
        intent=await db.scalar(select(Intent).where(Intent.draft_id==job.subject).with_for_update())
        if intent and (intent.user_id!=job.owner or intent.accepted_generation_id or intent.conversation_id):
            raise Unconfirmed("reference_active")
        ref=drafts.media(source)
    elif job.kind=="orphan":
        gen=await db.get(Gen,job.subject,with_for_update=True,populate_existing=True)
        source=await db.get(Attempt,job.subject,with_for_update=True,populate_existing=True)
        if (not source or source.user_id!=job.owner or not gen or gen.user_id!=job.owner
                or gen.state not in SETTLED or gen.phase in ("commit_unknown","commit_prepared","reconcile_exhausted")
                or gen.state=="success" and (not gen.commit_marker or not gen.round_id or not source.delivery.get("final"))):
            raise Unconfirmed("commit_unknown")
        item=(source.delivery or {}).get("synthesis",{}).get("assets",{}).get(str(job.position),{})
        if item.get("state") not in ("cleanup_pending","unbound"):
            raise Unconfirmed("reference_unknown")
        ref=asset(item)
    else:
        raise Unconfirmed("scope_changed")
    if (job.authority!=signature(job,ref) or ref.audio_id!=job.audio
            or not ref.object_key.startswith("chat-voice/"+env+"/")):
        raise Unconfirmed("scope_changed")
    for model in (Audio,VoiceDraft):
        q=select(model).where(or_(model.audio_id==ref.audio_id,model.object_key==ref.object_key))
        if any(row is not source for row in await db.scalars(q.with_for_update())):
            raise Unconfirmed("reference_active")
    # 另一代即使还没有正式消息也可能持有未核实的上传定位。
    q=select(Attempt).where(cast(Attempt.delivery["synthesis"]["assets"],String).contains(ref.audio_id))
    for attempt in await db.scalars(q.with_for_update()):
        for pos,item in attempt.delivery["synthesis"]["assets"].items():
            if attempt is source and str(job.position)==pos:
                continue
            if ref.audio_id==item.get("audio_id") or ref.object_key==item.get("object_key"):
                raise Unconfirmed("reference_unknown")
    return source,ref


async def perform(db,job,env,*,storage=None,run=None):
    if job.status=="deleted":
        return True
    job.checked=False
    try:
        source,ref=await verify(db,job,env,run)
    except Unconfirmed as exc:
        job.status,job.failure="paused",str(exc)
        job.state_at=datetime.utcnow()
        job.due=job.state_at+timedelta(minutes=5)
        return False
    job.checked=True
    job.attempts+=1
    job.state_at=datetime.utcnow()
    try:
        store=storage or VoiceStorage.configured(env)
        if store.prefix!="chat-voice/"+env+"/":
            raise StorageError("scope_changed")
        if run:
            # 在冻结区间记录到维护清单，不能再向已冻结的计量表追写。
            await asyncio.to_thread(store.delete,ref)
        else:
            await meter.storage_io(db,store,"delete",ref,ref,local_transaction=True)
    except (StorageError,TimeoutError,OSError):
        job.failure,job.status="delete_unconfirmed","failed"
        job.due=datetime.utcnow()+timedelta(minutes=min(60,2**min(job.attempts-1,6)))
        if job.kind=="message":
            source.cleanup_status="failed"
        elif job.kind=="draft":
            source.cleanup_due=job.due
        log.warning("chat_voice_cleanup_failed job=%s",job.id)
        return False
    job.status,job.failure="deleted",None
    if job.kind=="message":
        source.cleanup_status="deleted"
    elif job.kind=="draft":
        drafts.clear_media(source)
    else:
        syn=source.delivery["synthesis"]
        pending={k:v for k,v in syn["assets"].items() if k!=str(job.position)}
        source.delivery={**source.delivery,"synthesis":{**syn,"assets":pending}}
    return True


async def process(sessions,jid,*,storage=None):
    async with sessions.begin() as db:
        await guard_business_write(db)
        job=await db.get(Job,jid,with_for_update=True)
        if not job or job.reset_id or job.due>datetime.utcnow() or job.status=="deleted":
            return
        await perform(db,job,environment(),storage=storage)


async def sweep(sessions,*,storage=None):
    env=environment()
    if env=="unconfigured":
        return
    await drafts.sweep(sessions,storage=storage)
    async with sessions.begin() as db:
        await guard_business_write(db)
        q=select(Attempt,Gen).join(Gen,Gen.generation_id==Attempt.generation_id).where(
            Gen.state.in_(SETTLED),func.json_extract(Attempt.delivery,"$.synthesis.assets").not_in(("{}","null")))
        for a,g in await db.execute(q):
            if not (a.delivery or {}).get("synthesis",{}).get("assets"):
                continue
            try:
                await queue_assets(db,a,g)
            except Unconfirmed:
                log.warning("chat_voice_asset_verification_deferred")
    async with sessions() as db:
        ids=list(await db.scalars(select(Job.id).where(Job.environment==env,Job.status!="deleted",
            Job.reset_id.is_(None),Job.due<=datetime.utcnow()).order_by(Job.due).limit(50)))
    for jid in ids:
        await process(sessions,jid,storage=storage)


async def panel(db,admin,params):
    q=select(Job).where(Job.environment==environment())
    if params.get("status"):
        q=q.where(Job.status==params["status"])
    if params.get("trigger"):
        q=q.where(Job.trigger==params["trigger"])
    if params.get("job"):
        q=q.where(Job.id==params["job"])
    rows=[]
    for j in await db.scalars(q.order_by(Job.state_at.desc()).limit(200)):
        rows.append(dict(id=j.id,trigger=j.trigger,kind=j.kind,status=j.status,failure=j.failure,
            checked=j.checked,retries=max(0,j.attempts-1),at=j.state_at.isoformat()+"Z",maintenance=bool(j.reset_id),
            retry=can_retry_cleanup(admin,authorized=not j.invalidated and not j.reset_id,failed=j.status=="failed")))
    return dict(environment=environment(),reasons=REASONS,items=rows)


async def retry(db,admin,body):
    if admin.role not in ("tech_ops","super_admin") or not admin.is_active:
        await log_operation(db,admin,"chat_voice","cleanup_result",f"{environment()} unknown role_denied")
        await db.commit()
        raise HTTPException(403,"无权重试清理")
    jid=body.get("id")
    reason=body.get("reason")
    valid=(set(body)=={"id","environment","reason"} and body.get("environment")==environment()
           and reason in REASONS and isinstance(jid,str) and len(jid)==36)
    await guard_business_write(db)
    job=await db.get(Job,jid,with_for_update=True,populate_existing=True) if valid else None
    allowed=job and can_retry_cleanup(admin,authorized=not job.invalidated and not job.reset_id
        and job.environment==environment(),failed=job.status=="failed")
    ref=job.id if job and job.environment==environment() else "unknown"
    result="denied"
    if allowed:
        # 操作日志写入与授权重查在同一锁内，审计不可用时不发删除请求。
        await log_operation(db,admin,"chat_voice","cleanup_retry",f"{environment()} {ref} {reason} begin")
        await db.flush()
        await perform(db,job,environment())
        result=job.status
    elif job and job.environment==environment() and job.status=="deleted" and not job.invalidated:
        result="deleted"
    await log_operation(db,admin,"chat_voice","cleanup_result",
                        f"{environment()} {ref} {reason if reason in REASONS else 'invalid'} {result}")
    await db.commit()
    if result in ("denied","paused"):
        raise HTTPException(409,"授权或引用无法核实，未执行删除")
    return dict(result=result)
