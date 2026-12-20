"""按首日、受理日、发送日与调用日分别归组。统计查询不修改业务状态。"""
from collections import Counter, defaultdict
from datetime import datetime
from math import ceil

from fastapi import HTTPException
from sqlalchemy import select

from backend.models import ChatVoiceMessage as Audio, VoiceDraft, ChatSendIntent
from backend.models.chat_lifecycle import ChatLifecycleEffect as Effect
from backend.services import chat_voice_records as records, chat_voice_usage as usage, chat_voice_timing as timing
from backend.services.chat_voice_reply import EXPLICIT, TECHNICAL

SETTLED = ("success","failed")
DIMENSIONS = {"start","end","channel","terminal","page_state","input","form","first_type","count","voice_count",
              "text_count","path","fallback","reason","model","version","voice_version","prompt","request","choice"}


def ratio(n,d):
    return {"n":n,"d":d}


def distribution(values):
    valid = sorted(v for v in values if v is not None and v>=0)
    n = len(valid)
    return dict(samples=n,missing=len(values)-n,mean=round(sum(valid)/n,2) if n else None,
                p50=valid[ceil(.50*n)-1] if n else None,p95=valid[ceil(.95*n)-1] if n else None)


def matches(rows,kind=None):
    selected=[r for r in rows if (r["request"]==kind if kind else r["request"] in EXPLICIT)]
    return ratio(sum(r["match"]=="full" for r in selected),len(selected))


def settle(groups, attempts, params):
    """先找组内首末，再筛各自的有效要求。不可先筛掉改口或新一轮再推算最终值。"""
    grouped=defaultdict(list)
    for r in groups:
        if r["state"]!="superseded":
            grouped[r["group"]].append(r)
    first,final=[],[]
    changes=pending=retrying=0
    for chain in grouped.values():
        valid=[r for r in chain if r["state"] in SETTLED]
        if valid and records.matches(valid[0],params):
            first.append(valid[0])
        latest=chain[-1]
        if not records.matches(latest,params):
            continue
        if latest["state"] not in SETTLED:
            pending+=1
            retrying+=latest["operation"]=="resend"
            continue
        final.append(latest)
        if latest["request"]=="text_only" and any(r["request"] in EXPLICIT for r in valid[:-1]):
            changes+=1
    rows=[r for r in attempts if r["state"] in SETTLED]
    planned=[r for r in rows if r["planned_voice"]]
    choices=[r for r in rows if r["choice"]!="unknown" and r["eligible"] is not None]
    eligible=[r for r in choices if r["eligible"]]
    required=[r for r in rows if r["request"] in EXPLICIT or r["choice"]=="voice"]
    fallback=[r for r in required if r["fallback"]]
    def selected(data):
        return ratio(sum(r["choice"]=="voice" for r in data),len(data))
    rates=dict(chat=ratio(sum(r["state"]=="success" and r["count"]>0 for r in final),len(final)),
        eligible=ratio(len(eligible),len(choices)),selected=selected(eligible),
        selected_auto=selected([r for r in eligible if r["request"]=="auto"]),
        selected_explicit=selected([r for r in eligible if r["request"] in EXPLICIT]),
        delivered=ratio(sum(r["voice_count"]>0 for r in planned),len(planned)),
        targets=ratio(sum(r["complete_targets"] for r in rows),sum(r["targets"] for r in rows)),
        bubbles=ratio(sum(r["voice_count"] for r in planned),sum(r["planned_voice"] for r in planned)),
        downgrade=ratio(len(fallback),len(required)),
        converted=ratio(sum(r["converted"] for r in planned),sum(r["planned_voice"] for r in planned)))
    for key,cohort in (("first",first),("final",final),("attempt",rows)):
        rates[key]=matches(cohort)
        for req in EXPLICIT:
            rates[key+"_"+req]=matches(cohort,req)
    counts=dict(pending=pending,retrying=retrying,changes=changes,
        superseded=sum(r["state"]=="superseded" for r in attempts),
        unknown=sum(r["request"]=="unknown" for r in rows),
        partial_degrade=sum(r["voice_count"]>0 for r in fallback),
        full_degrade=sum(r["voice_count"]==0 for r in fallback),
        no_plan=sum(not r["planned_voice"] for r in fallback),
        unavailable=sum(r["before_call"] for r in fallback),
        round_total=len({r["round"] for r in rows if r["round"]}),
        delivered_voice=sum(r["voice_count"] for r in rows),converted_total=sum(r["converted"] for r in planned))
    parts=dict(forms=Counter(r["form"] for r in rows),choices=Counter(r["choice"] for r in eligible),
        actual=Counter(r["match"] for r in rows if r["request"] in EXPLICIT),
        final_match=Counter(r["match"] for r in final if r["request"] in EXPLICIT),
        first_match=Counter(r["match"] for r in first if r["request"] in EXPLICIT))
    return rates,counts,parts


def enrich(row,a):
    data=a.delivery or {}
    items=data.get("arrangement",{}).get("items",[])
    voice={n for n,m in enumerate(items,1) if m.get("type")=="voice"}
    return dict(row,converted=len(voice.intersection(row["fallback"])),
        before_call=not row["tts_calls"] and data.get("permission",{}).get("reason") in TECHNICAL)


def measure(data):
    """同批同阶段各取一次。回放计时按气泡独立统计。"""
    buckets=defaultdict(list)
    for row,snap in data:
        if row["state"] not in SETTLED:
            continue
        state=row["page_state"] or "unknown"
        if (snap.get("action") or {}).get("clock_id") and (snap.get("result") or {}).get("clock_id") and (
                snap["action"]["clock_id"]!=snap["result"]["clock_id"]):
            state="cross_device"
        values=snap["durations"]
        keys=set(values)
        keys.update(snap.get("missing",[]))
        if row["state"]=="success":
            keys.update(("ready_ms","received_ms","complete_ms"))
        else:
            keys.add("failure_ms")
        if row["operation"]=="resend" and row["state"]=="success":
            keys.update(("retry_received_ms","retry_ready_ms"))
        if (snap.get("action") or {}).get("pauses"):
            keys.update(("resume_received_ms","resume_ready_ms"))
        if row["input"] in ("voice","mixed") and (snap.get("action") or {}).get("source") in ("release","limit","retry_send"):
            keys.add("first_to_accepted_ms")
            if snap["action"]["source"]=="retry_send":
                keys.add("retry_send_accepted_ms")
                values=dict(values,retry_send_accepted_ms=values.get("to_accepted_ms"))
        for k in keys:
            buckets[(row["terminal"],state,row["state"],k)].append(values.get(k))
        for play in snap.get("plays",{}).values():
            buckets[(row["terminal"],state,row["state"],"play_ms")].append(
                play.get("elapsed_ms") if isinstance(play,dict) else play)
    return [dict(terminal=t,page=p,state=s,metric=k,**distribution(v))
            for (t,p,s,k),v in sorted(buckets.items(),key=lambda item:str(item[0]))]


def period(query,field,start,stop):
    if start:
        query=query.where(field>=start)
    if stop:
        query=query.where(field<stop)
    return query


async def input_and_use(db,env,start,stop,params,attempts,rates,counts,parts):
    # 语音发送日是独立时间轴，不能用调用日或播放日代替。
    ids=None
    if set(params)-{"start","end","channel"}:
        matches=await records.evidence(db,{k:v for k,v in params.items() if k not in ("start","end")},by_group=False)
        ids={m["message_id"] for _,a,g in matches for m in (a.delivery or {}).get("final",{}).get("items",[])}
        ids.update(a.trigger_message_id for _,a,g in matches if a.trigger_message_id)
    q=period(select(Audio),Audio.created_at,start,stop)
    if ids is not None:
        q=q.where(Audio.conversation_id.in_(ids))
    audio=[a for a in await db.scalars(q) if a.object_key.startswith("chat-voice/"+env+"/")]
    sent=[a for a in audio if a.role=="user"]
    clips=[a for a in audio if a.role=="assistant"]
    counts.update(senders=len({a.user_id for a in sent}),accepted=len(sent),input_ms=sum(a.duration_ms for a in sent))
    rates["play"]=ratio(sum(a.heard_at is not None for a in clips),len(clips))
    rates["view"]=ratio(sum(a.transcript_viewed_at is not None for a in clips),len(clips))
    q=period(select(VoiceDraft).where(VoiceDraft.environment==env),VoiceDraft.created_at,start,stop)
    if params.get("terminal"):
        q=q.where(VoiceDraft.terminal==params["terminal"])
    drafts=list(await db.scalars(q))
    settled=[d for d in drafts if d.state not in ("cancelled","expired","receiving","recognizing","retryable")
             and type((d.usage or {}).get("usable")) is bool]
    rates["recognition"]=ratio(sum(d.usage["usable"] for d in settled),len(settled))
    parts["drafts"]=Counter(d.state for d in drafts)
    counts.update(empty=sum(d.state=="rerecord" and d.samples==0 for d in drafts),
        interrupted=sum((d.usage or {}).get("outcome")=="interrupted" for d in drafts),
        retry_upload=sum(len((d.usage or {}).get("prior",[])) for d in drafts),
        retry_send=sum((a.timing or {}).get("action",{}).get("source")=="retry_send" for _,a,_ in attempts))
    intents=list(await db.scalars(period(select(ChatSendIntent).where(ChatSendIntent.accepted_generation_id.is_(None)),
                                         ChatSendIntent.prepared_at,start,stop)))
    counts.update(abandon_pending=sum(i.abandon_requested_at is not None and not i.abandoned_at for i in intents),
                  abandoned=sum(i.abandoned_at is not None for i in intents))


async def report(db,params,role):
    params={k:v for k,v in params.items() if v and k!="page"}
    if set(params)-DIMENSIONS:
        raise HTTPException(422,"仅支持汇总维度")
    start,stop=records.dates(params)
    env=records.environment()
    scope=dict(environment=env,channel=params.get("channel","h5"))
    attempts=await records.evidence(db,{**params,**scope},by_group=False)
    groups=await records.evidence(db,{**scope,**{k:params[k] for k in ("start","end") if k in params}})
    rates,counts,parts=settle([r for r,_,_ in groups],[enrich(r,a) for r,a,_ in attempts],params)
    await input_and_use(db,env,start,stop,params,attempts,rates,counts,parts)
    calls=await usage.calls(db,env,start,stop)
    tts=[c for c in calls if not c.testing and c.kind=="tts"]
    rates["tts"]=ratio(sum(c.valid is True for c in tts),sum(c.valid is not None for c in tts))
    counts.update(tts_unknown=sum(c.valid is None for c in tts),tts_calls=len(tts),testing=sum(c.testing for c in calls))
    parts["tts_results"]=Counter(c.outcome for c in tts)
    parts["models"]=Counter(c.model for c in tts)
    gids=[a.generation_id for _,a,g in attempts]
    parts["step6"]=Counter(await db.scalars(select(Effect.state).where(
        Effect.owner_kind=="chat",Effect.owner_id.in_(gids),Effect.effect_kind=="step6")))
    times=[]
    parts.update({k:Counter() for k in ("reasons","routes","styles","control","processing","listening","timing_source")})
    for row,a,g in attempts:
        d=a.delivery or {}
        orig=await timing.original_attempt(db,a) if a.operation=="resend" else None
        snap=timing.snapshot(a,g,orig,await db.get(records.Gen,orig.generation_id) if orig else None)
        times.append((row,snap))
        parts["timing_source"][(snap["action"] or {}).get("source","unknown")]+=1
        for k,v in (("routes",d.get("permission",{}).get("reason")),("processing",row["processing_reason"]),
                    ("listening",row["listening"]),("reasons",row["reason"] or row["failed_stage"])):
            if v:
                parts[k][v]+=1
        syn=d.get("synthesis",{})
        for item in d.get("arrangement",{}).get("items",[]):
            if item.get("type")=="voice":
                parts["styles"][item.get("style") or "natural"]+=1
        for key,call in syn.get("calls",{}).items():
            if call.get("call_id"):
                parts["control"][call.get("model") or "unknown"]+=1
                if key.endswith(".2"):
                    counts["standard_retry"]=counts.get("standard_retry",0)+1
    return dict(environment=env,as_of=records.stamp(datetime.utcnow()),start=params.get("start"),end=params.get("end"),
        timezone="Asia/Shanghai",rates=rates,counts=counts,parts=parts,times=measure(times),
        can_drill=role in ("super_admin","observer","ops_admin"),technical=role=="tech_ops")
