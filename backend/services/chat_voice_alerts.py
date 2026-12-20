"""按规则核对已存在的证据，异常只保存类别和受控引用。"""
from collections import Counter
from datetime import datetime
from hashlib import sha256
import logging
import re

from fastapi import HTTPException
from sqlalchemy import and_, select
from sqlalchemy.exc import IntegrityError
from backend.models import VoiceAlert, ChatVoiceMessage, ChatSendIntent, ChatGroupAttempt, ConversationLog, VoiceGrant
from backend.models.chat_lifecycle import ChatGeneration, ChatLifecycleEffect, ChatSubmission
from backend.services import chat_voice_records as records
from backend.services.chat_voice_delivery import FALLBACK
from backend.utils.admin_auth import log_operation

log=logging.getLogger(__name__)
CODES={
    "voice_only_text":("delivery","只收语音却无依据发文字"),"restricted_voice":("delivery","禁听期间交付语音"),
    "no_reason":("delivery","回退没有技术依据"),"missing":("delivery","必要气泡缺失或重复"),
    "abandoned":("admission","放弃后仍受理"),"stale_fact":("memory","旧事实覆盖更新的更正"),
    "target":("delivery","指定目标未完成却记为满足"),"old_group":("admission","旧组被误重试"),
    "duplicate":("commit","重复提交或重复派发 Step6"),"disclosure":("access","默认读取含语音文稿"),
    "unaudited":("access","播放缺少有效审计"),"revoked":("access","撤权后访问仍有效"),
    "audit_pending":("access","撤权审计待补记"),
}


def reference(value):
    return value if isinstance(value,str) and re.fullmatch(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}",value) else (
        "ref-"+sha256(str(value).encode()).hexdigest()[:24])


def signal(code,ref):
    if code in CODES:
        log.error("chat_voice_alert code=%s ref=%s",code,reference(ref))


async def note(db,code,ref):
    env=records.environment()
    ref=reference(ref)
    if code not in CODES or await db.get(VoiceAlert,(env,code,ref)):
        return
    try:
        async with db.begin_nested():
            db.add(VoiceAlert(environment=env,code=code,reference=ref))
            await db.flush()
    except IntegrityError:
        if not await db.get(VoiceAlert,(env,code,ref)):
            raise
    else:
        signal(code,ref)


def anomalies(row,data,*,actual=None,abandoned=False,stale=False,old_group=False,duplicate=False,
              disclosed=False,unaudited=False,revoked=False):
    found=set()
    final=data.get("final",{})
    items=final.get("items",[])
    plan=data.get("arrangement",{}).get("items",[])
    if data.get("failure")=="invalid_delivery":
        found.add("missing")
    if row["state"]=="success":
        ids=[m.get("message_id") for m in items]
        if (len(ids)!=len(set(ids)) or not items or len(plan)!=len(items)
                or [m.get("position") for m in items]!=list(range(1,len(items)+1))
                or actual is not None and actual!={m["message_id"]:m["type"] for m in items}):
            found.add("missing")
        for n,m in enumerate(items):
            if m["type"]=="voice" and data.get("restricted"):
                found.add("restricted_voice")
            if m["type"]!="text":
                continue
            if m.get("fallback") not in FALLBACK:
                if row["request"]=="voice_only":
                    found.add("voice_only_text")
                if (m.get("fallback") or (n<len(plan) and plan[n]["type"]=="voice"
                        and not data.get("restricted_at_commit"))):
                    found.add("no_reason")
        if final.get("voice_satisfied") and (row["match"]!="full" or row["complete_targets"]<row["targets"]):
            found.add("target")
    for cond,key in ((abandoned,"abandoned"),(stale,"stale_fact"),(old_group,"old_group"),
                     (duplicate,"duplicate"),(disclosed,"disclosure"),(unaudited,"unaudited"),(revoked,"revoked")):
        if cond:
            found.add(key)
    return found


async def scan(db):
    """独立巡检，不在报表 GET 或聊天事务中纠正数据。"""
    env=records.environment()
    entries=await records.evidence(db,dict(environment=env))
    ids=[g.generation_id for _,_,g in entries]
    steps=Counter(await db.scalars(select(ChatLifecycleEffect.owner_id).where(
        ChatLifecycleEffect.owner_kind=="chat",ChatLifecycleEffect.effect_kind=="step6",ChatLifecycleEffect.owner_id.in_(ids))))
    rounds=Counter(g.round_id for _,_,g in entries if g.round_id)
    delivered={}
    q=select(ConversationLog.round_id,ConversationLog.id,ConversationLog.message_type,ChatVoiceMessage.audio_id).outerjoin(
        ChatVoiceMessage,and_(ChatVoiceMessage.conversation_id==ConversationLog.id,
            ChatVoiceMessage.user_id==ConversationLog.user_id,ChatVoiceMessage.role=="assistant")).where(
            ConversationLog.role=="assistant",ConversationLog.round_id.in_(list(rounds)))
    for rid,mid,kind,aid in await db.execute(q):
        delivered.setdefault(rid,{})[mid]="missing" if kind=="voice" and not aid else kind
    latest={}
    orders={}
    for row,a,g in entries:
        data=a.delivery or {}
        if not data.get("input") and not data.get("permission"):
            continue
        stale=False
        for fact in data.get("memory",{}).get("facts",[]):
            if fact.get("receipt") and fact.get("doc_id") and type(fact.get("order")) is int:
                k=(a.user_id,fact["doc_id"])
                stale |= fact["order"]<orders.get(k,0)
                orders[k]=max(orders.get(k,0),fact["order"])
        for code in anomalies(row,data,actual=delivered.get(g.round_id,{}),stale=stale,
                duplicate=steps[a.generation_id]>1 or rounds[g.round_id]>1,
                old_group=a.operation=="resend" and latest.get(a.user_id,a.group_id)!=a.group_id):
            await note(db,code,a.generation_id)
        latest[a.user_id]=a.group_id
    q=select(ChatSubmission.accepted_generation_id).join(ChatSendIntent,and_(
        ChatSendIntent.user_id==ChatSubmission.user_id,ChatSendIntent.request_id==ChatSubmission.request_id)).where(
        ChatSubmission.operation=="send",ChatSendIntent.abandoned_at.is_not(None),ChatSubmission.accepted_generation_id.is_not(None))
    for gid in await db.scalars(q):
        await note(db,"abandoned",gid)
    for rev in await db.scalars(select(VoiceGrant.revision).where(VoiceGrant.environment==env,VoiceGrant.pending_audit)):
        await note(db,"audit_pending",rev)


async def panel(db,params):
    env=records.environment()
    start,stop=records.dates(params)
    q=select(VoiceAlert).where(VoiceAlert.environment==env)
    if params.get("environment") and params["environment"]!=env:
        raise HTTPException(422,"仅可查看本环境")
    if start:
        q=q.where(VoiceAlert.at>=start)
    if stop:
        q=q.where(VoiceAlert.at<stop)
    rows=[]
    for item in await db.scalars(q.order_by(VoiceAlert.at.desc())):
        stage,label=CODES.get(item.code,("unknown","其他异常"))
        status=item.resolution or "pending"
        if any(params.get(k) and params[k]!=v for k,v in (
            ("stage",stage),("code",item.code),("resolution",status),("reference",item.reference))):
            continue
        rows.append(dict(stage=stage,label=label,code=item.code,reference=item.reference,at=records.stamp(item.at),
            resolution=status,reviewed_at=records.stamp(item.reviewed_at),actor=item.reviewed_by))
    totals={}
    for item in rows:
        group=totals.setdefault(item["code"],dict(label=item["label"],count=0,latest=item["at"]))
        group.update(first=item["at"],count=group["count"]+1)
    try:
        low=int(params.get("minimum",0))
    except ValueError:
        raise HTTPException(422,"次数应为整数") from None
    totals={k:v for k,v in totals.items() if v["count"]>=low}
    unresolved=[]
    q=select(ChatSendIntent).where(ChatSendIntent.abandon_requested_at.is_not(None))
    for intent in await db.scalars(q.order_by(ChatSendIntent.abandon_requested_at.desc()).limit(100)):
        token=reference((intent.user_id,intent.request_id))
        if not params.get("reference") or params["reference"]==token:
            unresolved.append(dict(reference=token,at=records.stamp(intent.abandon_requested_at),
                result="abandoned" if intent.abandoned_at else "accepted" if intent.accepted_generation_id else "unverified"))
    return dict(environment=env,events=[i for i in rows if i["code"] in totals],summary=totals,abandon=unresolved,
                rules={k:v[1] for k,v in CODES.items()})


async def review(db,admin,body):
    if (set(body)!={"code","reference","resolution","environment"} or body["environment"]!=records.environment()
            or not all(isinstance(v,str) for v in body.values()) or body["code"] not in CODES
            or body["resolution"] not in ("handled","verified")):
        raise HTTPException(422,"无效的告警操作")
    key=(body["environment"],body["code"],body["reference"])
    row=await db.get(VoiceAlert,key,with_for_update=True,populate_existing=True)
    if not row or (row.resolution,body["resolution"]) not in ((None,"handled"),("handled","verified")):
        raise HTTPException(409,"状态已变更，请刷新")
    row.reviewed_by,row.reviewed_at,row.resolution=admin.id,datetime.utcnow(),body["resolution"]
    await log_operation(db,admin,"chat_voice","alarm_"+row.resolution," ".join(key))
    await db.commit()
    return dict(result=row.resolution)
