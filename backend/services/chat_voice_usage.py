"""分开计量供应商、对象请求和回放字节。只有明确的回执或实测数据可以计价。"""
import asyncio
from contextvars import ContextVar
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import logging
import os
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.models import VoiceUsage, ChatVoiceMessage, VoiceDraft, ChatGroupAttempt
from backend.services.chat_voice_capabilities import ASR_RESOURCE, TTS_RESOURCE

logger = logging.getLogger(__name__)
_events = ContextVar("chat_oss_events", default=None)
UNITS = dict(asr="ms",tts="char",call="ms",request="request",playback="byte",stock="byte")


def location(kind):
    prefix = "CHAT_VOICE_OSS_" if kind in ("request","playback","stock") else "CHAT_VOICE_PROVIDER_"
    return tuple(os.getenv(prefix+key) or "unknown" for key in ("REGION","TIER"))


def entry(env, kind, subject, info, *, testing=False, at=None):
    when = info.get("started_at") or at
    if isinstance(when, str):
        when = datetime.fromisoformat(when)
    if when and when.tzinfo:
        when = when.astimezone(timezone.utc).replace(tzinfo=None)
    field = {"asr":"duration_ms","call":"duration_ms","tts":"billed_chars"}.get(kind,"quantity")
    quantity = info.get(field)
    region,tier = location(kind)
    return VoiceUsage(environment=env,kind=kind,subject=subject,testing=testing,at=when or datetime.utcnow(),
        call_id=info.get("call_id") or str(uuid4()),model=info.get("model") or ("bigmodel" if kind=="asr" else "unknown"),
        quantity=quantity if type(quantity) is int and quantity>=0 else None,valid=info.get("valid"),
        region=region,tier=tier,elapsed_ms=info.get("elapsed_ms"),outcome=info.get("outcome","unknown"))


async def record(db, item):
    # 同一供应商回执重放不累加，晚到的确定计量只补缺失字段。
    key = (item.environment,item.kind,item.call_id,item.testing)
    try:
        async with db.begin_nested():
            db.add(item)
            await db.flush()
    except IntegrityError:
        old = await db.get(VoiceUsage,key,with_for_update=True,populate_existing=True)
        if not old or old.subject!=item.subject:
            raise
        if old.quantity is None:
            old.quantity = item.quantity
        if old.valid is None and item.valid is not None:
            old.valid,old.outcome = item.valid,item.outcome


def request(action, function, *args, **kwargs):
    """仅在实际进入存储 SDK 时记一笔。校验文件的 GET 不算用户回放。"""
    events = _events.get()
    if events is None:
        return function(*args,**kwargs)
    item = dict(model=action,quantity=1,started_at=datetime.utcnow(),outcome="unknown")
    events.append(item)
    result = function(*args,**kwargs)
    item["outcome"] = "success"
    return result


async def storage_io(connection, store, action, ref, *args, playback=False, local_transaction=False, **kwargs):
    """每次工作线程独立收集。外层超时后实际已发出的存储请求仍结算。"""
    events = []
    method = getattr(store,action)
    def run():
        token = _events.set(events)
        try:
            data = method(*args,**kwargs)
            if playback and events:
                events.append(dict(model="GET",quantity=len(data),started_at=events[-1]["started_at"],
                                   outcome="success",playback=True))
            return data
        finally:
            _events.reset(token)

    async def invoke():
        try:
            return await asyncio.to_thread(run)
        finally:
            if events:
                env = store.prefix.split("/")[1]
                items = [entry(env,"playback" if x.get("playback") else "request",ref.audio_id,x) for x in events]
                try:
                    if local_transaction:
                        connection.add_all(items)
                    else:
                        async with sessions.begin() as db:
                            db.add_all(items)
                except Exception:
                    logger.error("chat_voice_storage_meter_failed count=%d",len(items))

    sessions = async_sessionmaker(connection.bind) if isinstance(connection,AsyncSession) else connection
    return await invoke() if local_transaction else await asyncio.shield(invoke())


def tariffs():
    try:
        rows = json.loads(os.getenv("CHAT_VOICE_PRICES","[]"))
        return rows if isinstance(rows,list) else []
    except ValueError:
        return []


def quote(item, rates):
    """按单条调用日、资源和合同计量单位计算。价目重叠或不完整时不给金额。"""
    if item.quantity is None or "unknown" in (item.region,item.tier,item.model):
        return {}
    day = item.at.date().isoformat()  # 价目有效日按 UTC。
    fields = dict(environment=item.environment,kind=item.kind,region=item.region,tier=item.tier,
                  model=item.model,unit=UNITS[item.kind],resource=dict(asr=ASR_RESOURCE,tts=TTS_RESOURCE,
                  call="doubao_s2s").get(item.kind,"oss"))
    hit = [r for r in rates if isinstance(r,dict) and all(r.get(k)==v for k,v in fields.items())
           and str(r.get("start","~"))<=day<str(r.get("end","")) and r.get("basis") and r.get("currency")]
    if len(hit)!=1:
        return {}
    try:
        r = hit[0]
        amount, scale = Decimal(str(r["price"])), Decimal(str(r["per"]))
        if not amount.is_finite() or not scale.is_finite() or amount<0 or scale<=0:
            return {}
        return dict(amount=str(item.quantity*amount/scale),currency=str(r["currency"]),basis=str(r["basis"]),
                    price=str(amount),per=str(scale))
    except (InvalidOperation,KeyError,ValueError,ArithmeticError):
        return {}


def summarize(rows,rates):
    result = {}
    for row in rows:
        bill = quote(row,rates)
        key = (row.testing,row.kind,row.model,row.region,row.tier,bill.get("currency"))
        group = result.setdefault(key,dict(testing=row.testing,kind=row.kind,model=row.model,region=row.region,
            tier=row.tier,unit=UNITS[row.kind],currency=bill.get("currency"),count=0,unknown=0,quantity=0,
            amount=Decimal(0),basis=[]))
        group["count"] += 1
        group["unknown"] += row.quantity is None
        group["quantity"] += row.quantity or 0
        if "amount" not in bill:
            group["amount"] = None
        elif group["amount"] is not None:
            group["amount"] += Decimal(bill["amount"])
            if bill["basis"] not in group["basis"]:
                group["basis"].append(bill["basis"])
    for group in result.values():
        if group["unknown"]==group["count"]:
            group["quantity"] = None
        if group["amount"] is not None:
            group["amount"] = str(group["amount"])
    return list(result.values())


async def calls(db, env, start, stop):
    q = select(VoiceUsage).where(VoiceUsage.environment==env)
    if start:
        q = q.where(VoiceUsage.at>=start)
    if stop:
        q = q.where(VoiceUsage.at<stop)
    return list((await db.scalars(q.order_by(VoiceUsage.at.desc(),VoiceUsage.call_id))).all())


async def stock(db, env):
    # 当前时点存量包括往月保留文件、尚未清理的草稿和临时合成，不按查询区间裁掉历史存量。
    prefix = "chat-voice/"+env+"/"
    objects = {}
    for model in (ChatVoiceMessage,VoiceDraft):
        q = select(model.audio_id,model.object_key,model.byte_size)
        if model is ChatVoiceMessage:
            q = q.where(model.cleanup_status!="deleted")
        else:
            q = q.where(model.environment==env,model.bound_message_id.is_(None))
        for aid,key,size in await db.execute(q):
            if key and key.startswith(prefix):
                objects[aid] = size
    pending = set()
    for stage in await db.scalars(select(ChatGroupAttempt.delivery["synthesis"])):
        for asset in (stage or {}).get("assets",{}).values():
            if (asset.get("object_key","").startswith(prefix) and asset.get("state") not in ("deleted","bound")
                    and asset.get("audio_id") not in objects):
                pending.add(asset.get("audio_id"))
    size = sum(x or 0 for x in objects.values())
    snapshot = entry(env,"stock","snapshot",dict(model="OSS",quantity=size))
    return dict(objects=len(objects),quantity=size,pending=len(pending),region=snapshot.region,
                tier=snapshot.tier,**quote(snapshot,tariffs()))


async def report(db, params, role, page, size):
    from backend.services import chat_voice_records as records
    env = records.environment()
    rows = await calls(db,env,*records.dates(params))
    rates = tariffs()
    data = dict(environment=env,as_of=records.stamp(datetime.utcnow()),groups=summarize(rows,rates),
                stock=await stock(db,env),page=page,size=size)
    if role not in ("super_admin","ops_admin","observer"):
        return data
    selection = rows[(page-1)*size:page*size]
    ids = {x.subject for x in selection if not x.testing}
    drafts = {d.draft_id:d for d in await db.execute(select(VoiceDraft.draft_id,VoiceDraft.state,
        VoiceDraft.bound_message_id).where(VoiceDraft.draft_id.in_(ids),VoiceDraft.environment==env))}
    mids = [d.bound_message_id for d in drafts.values() if d.bound_message_id]
    attempts = {}
    for a,g in await db.execute(select(ChatGroupAttempt,records.Gen).join(
            records.Gen,records.Gen.generation_id==ChatGroupAttempt.generation_id).where(
            ChatGroupAttempt.generation_id.in_(ids) | ChatGroupAttempt.trigger_message_id.in_(mids))):
        r=records.classify(a,g)
        if r["environment"]!=env:
            continue
        attempts[a.generation_id] = r
        if a.trigger_message_id and a.operation=="send":
            attempts[a.trigger_message_id] = r
    details = []
    for item in selection:
        draft = drafts.get(item.subject)
        a = {} if item.testing else attempts.get(draft.bound_message_id if draft else item.subject,{})
        details.append(dict(kind=item.kind,testing=item.testing,subject=item.subject,at=records.stamp(item.at),
            call_id=item.call_id,outcome=item.outcome,model=item.model,elapsed_ms=item.elapsed_ms,
            quantity=item.quantity,unit=UNITS[item.kind],group=a.get("group"),state=a.get("state"),
            fallback=bool(a.get("fallback")),generation=a.get("generation"),draft_state=draft.state if draft else None,
            **quote(item,rates)))
    return dict(data,total=len(rows),items=details)
