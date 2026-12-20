"""只读 H5 发送与交付证据。按原组首日查询，列表和统计使用同一组判定。"""
from datetime import date, datetime, timedelta
import re

from fastapi import HTTPException
from sqlalchemy import and_, func, select

from backend.models import ChatGroupAttempt as Attempt, ChatVoiceListening, ChatVoiceMessage, ConversationLog
from backend.models.chat_lifecycle import ChatGeneration as Gen, ChatGenerationMessage, ChatResendQuota
from backend.models.chat_send import ChatSendIntent
from backend.services import chat_voice_timing as timing, chat_lifecycle as life
from backend.services.chat_voice_admin import environment
from backend.services.chat_voice_reply import ENUMS, EXPLICIT
from backend.services.chat_voice_listening import read_listening
from backend.services.chat_voice_terminal import terminal

ZONE = timedelta(hours=8)
FILTERS = ("environment","channel","terminal","version","model","prompt","input","request","choice",
           "listening","path","form","reason","match","state","group","generation","round","page_state",
           "count","fallback","voice_version","first_type","voice_count","text_count","eligible","user")
TECH = {"environment","channel","terminal","version","model","prompt","path","state","reason","generation","voice_version"}


def dates(params):
    try:
        start = date.fromisoformat(params["start"]) if params.get("start") else None
        stop = date.fromisoformat(params["end"]) if params.get("end") else None
        if start and stop and start > stop:
            raise ValueError()
        return (datetime.combine(start, datetime.min.time())-ZONE if start else None,
                datetime.combine(stop, datetime.min.time())-ZONE+timedelta(days=1) if stop else None)
    except (ValueError, OverflowError):
        raise HTTPException(422, "请核对查询日期") from None


def subset(obj, keys):
    return {k: obj[k] for k in keys.split() if k in (obj or {})}


def code(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", value) else None


def stamp(value):
    return life.iso(value) if value else None


def intent(a):
    req = a.requirement or {}
    key = req.get("voice_request", "unknown")
    return (req.get("conflict_voice_request") or key) if key == "conflict" else key


def classify(a, g):
    d = a.delivery or {}
    req = intent(a)
    inp, syn, arr = (d.get(k, {}) for k in ("input","synthesis","arrangement"))
    final = d.get("final", {})
    items = final.get("items", [])
    voices = sum(i["type"] == "voice" for i in items)
    planned = sum(i["type"] == "voice" for i in arr.get("items", []))
    info = d.get("targets", {})
    targets = info.get("items", [])
    results = {x["ref"]: x for x in final.get("targets", [])}
    delivered={m["message_id"] for m in items if m.get("type")=="voice"}
    def covered(t):
        proof=results.get(t["ref"],{})
        ids=proof.get("message_ids",[])
        positions=arr.get("target_map",{}).get(t["ref"],[])
        expected=[m["message_id"] for m in items if m["position"] in positions]
        return bool(t.get("matched") and proof.get("complete") and ids and set(ids)<=delivered
                    and len(expected)==len(positions) and set(expected)==set(ids))
    complete=sum(covered(t) for t in targets)
    if req not in EXPLICIT:
        match = "unknown" if req == "unknown" else "na"
    elif g.state not in ("success", "failed"):
        match = "unsettled"
    elif info.get("status") == "unverified" or (g.state == "success" and (
            not items or any(t["ref"] not in results for t in targets))):
        match = "unverified"
    elif g.state != "success":
        match = "none"
    elif req == "voice_only":
        match = "full" if voices == len(items) and complete==len(targets) else "partial" if voices else "none"
    elif targets:
        match = "full" if complete == len(targets) else "partial" if complete else "none"
    else:
        match = "full" if voices else "none"
    model = {k:v for k,v in d.get("model", []) if k in ENUMS and v in ENUMS[k]}
    mode = model.get("reply_mode")
    issues = d.get("issues", [])
    if any(x.startswith("reply_mode:") for x in issues):
        mode = "invalid"
    elif mode=="voice" and type(dict(d.get("model",[])).get("need_voice_processing")) is not bool:
        mode = "invalid"
    if not mode:
        mode = "missing" if "model" in d else "unknown"
    types = set(inp.get("input_types", []))
    form = ("mixed" if 0 < voices < len(items) else "voice" if voices else "text") if items else (
        "status" if d.get("permission", {}).get("route") == "status" else g.state)
    reason = (terminal(g,a)["reason"] if g.state == "failed" else
              next((i["fallback"] for i in items if i.get("fallback")), None) or g.reason)
    proc = d.get("processing", {})
    device = (a.timing or {}).get("result", {})
    permission = d.get("permission", {})
    allowed = (not inp.get("reply_reason") and not inp.get("budget_closed") and not d.get("restricted")
               and permission.get("route") != "blocked" and req not in ("text_only","conflict")
               and "invalid_business" not in issues) if inp else None
    return dict(group=a.group_id, generation=a.generation_id, user=a.user_id, operation=a.operation,
        previous=a.previous_generation_id, closed_by=a.closed_by_generation_id, round=g.round_id,
        channel=a.channel, environment=inp.get("environment",environment()), state=g.state, phase=g.phase,
        accepted=stamp(g.accepted_at), ended=stamp(g.terminal_at), terminal=inp.get("terminal") or (a.playback or {}).get("terminal"),
        model=code(inp.get("model_id")), prompt=inp.get("prompt_version"), version=inp.get("config_version"),
        voice_version=code(syn.get("voice_version")), input="mixed" if len(types)>1 else next(iter(types),None),
        request=req, choice=mode, listening=d.get("listening",{}).get("outcome"), eligible=allowed,
        path=proc.get("path") or permission.get("route"), processing_reason=code(proc.get("reason")),
        calls=proc.get("calls"), form=form, reason=code(reason), count=len(items), planned_voice=planned,
        planned_text=len(arr.get("items", []))-planned, voice_count=voices, text_count=len(items)-voices,
        fallback=[i["position"] for i in items if i.get("fallback")], match=match,
        targets=len(targets), complete_targets=complete, first_type=items[0]["type"] if items else None,
        page_state=device.get("page"), failed_stage=code(d.get("failure")),
        tts_calls=sum(bool(x.get("call_id")) for x in syn.get("calls", {}).values()))


def matches(row, params, fields=FILTERS):
    for key in fields:
        if not params.get(key):
            continue
        value = bool(row[key]) if key == "fallback" else row.get(key)
        if str(value if value is not None else "unknown").lower() != params[key].lower():
            return False
    return True


def technical(row):
    return subset(row, "generation environment terminal channel accepted ended version prompt model voice_version "
                       "state phase path calls tts_calls processing_reason failed_stage reason")


def fault(row):
    return (row["state"] != "success" or row["reason"] or row["fallback"] or row["failed_stage"]
            or row["processing_reason"] in ("failed","timeout","unavailable","invalid"))


async def evidence(db, params, *, by_group=True):
    start, stop = dates(params)
    query = select(Attempt, Gen).join(Gen, and_(Gen.generation_id == Attempt.generation_id, Gen.user_id == Attempt.user_id))
    if by_group and (start or stop):
        heads = query.with_only_columns(Attempt.group_id, func.min(Gen.accepted_at).label("first")).group_by(Attempt.group_id).subquery()
        query = query.join(heads, heads.c.group_id == Attempt.group_id)
        when = heads.c.first
    else:
        when = Gen.accepted_at
    if start:
        query = query.where(when >= start)
    if stop:
        query = query.where(when < stop)
    if params.get("group"):
        query = query.where(Attempt.group_id == params["group"])
    if params.get("user"):
        query = query.where(Attempt.user_id == params["user"])
    if params.get("generation"):
        query = query.where(Attempt.generation_id == params["generation"])
    if params.get("round"):
        query = query.where(Gen.round_id == params["round"])
    mid = params.get("message")
    if mid:
        if not re.fullmatch("[1-9][0-9]{0,9}", mid):
            raise HTTPException(422,"请填写正式消息号")
        query = query.where(Attempt.generation_id.in_(select(ChatGenerationMessage.generation_id)
                .where(ChatGenerationMessage.conversation_id == int(mid))) |
                Gen.round_id.in_(select(ConversationLog.round_id).where(ConversationLog.id == int(mid))))
    rows = await db.execute(query.order_by(Gen.accepted_at, Gen.state_revision))
    return [(r,a,g) for a,g in rows if matches(r:=classify(a,g),params)]


async def eligibility(db, uid):
    from backend.services.chat_groups import candidate
    from backend.services.chat_service import capacity
    choice = await candidate(db,uid,datetime.utcnow())
    result = await capacity(db,uid)
    if choice:
        result.update(choice.fields(),can_resend=not choice.limited,
                      retry_denied_reason="limit" if choice.limited else None)
    return result


async def listing(db, params, role, page, size):
    tech = role == "tech_ops"
    if tech and set(params) - TECH - {"page","size","start","end"}:
        raise HTTPException(403,"无权查询会话")
    cohort=params.get("cohort")
    if cohort in ("first","final"):
        base={k:v for k,v in params.items() if k in ("start","end","environment","channel")}
        grouped={}
        for event in await evidence(db,base):
            r=event[0]
            if r["state"]=="superseded":
                continue
            if cohort=="first":
                if r["state"] in ("success","failed"):
                    grouped.setdefault(r["group"],event)
            else:
                grouped[r["group"]]=event
        rows=[e for e in grouped.values() if e[0]["state"] in ("success","failed") and matches(e[0],params)]
    else:
        rows = await evidence(db,params,by_group=cohort!="attempt")
    if params.get("unsatisfied")=="yes":
        rows=[e for e in rows if e[0]["match"] in ("none","partial","unverified")]
    if params.get("explicit")=="yes":
        rows=[e for e in rows if e[0]["request"] in EXPLICIT]
    if tech:
        rows = [item for item in rows if fault(item[0])]
    if params.get("retry"):
        eligible = {}
        selected = []
        for row,a,g in rows:
            if a.user_id not in eligible:
                eligible[a.user_id] = await eligibility(db,a.user_id)
            current = eligible[a.user_id]
            can = current.get("can_resend") and current.get("group_id")==a.group_id and current.get("group_version")==str(g.state_revision)
            if params["retry"] == ("yes" if can else "no"):
                selected.append((row,a,g))
        rows = selected
    items = [technical(r) if tech else r for r,_,_ in reversed(rows)]
    pos=(page-1)*size
    return dict(total=len(items), items=items[pos:pos+size], page=page, size=size, technical=tech,
                environment=environment(), timezone="Asia/Shanghai", as_of=stamp(datetime.utcnow()))


def sanitized_memory(data):
    if not data:
        return None
    return dict(window=data.get("window"), selected=[subset(m,"id seq group generation original accepted") for m in data.get("selected",[])],
        excluded=[subset(m,"id reason") for m in data.get("excluded",[])],
        facts=[subset(f,"origin sources order reason result receipt index") for f in data.get("facts",[])] if "facts" in data else None,
        relationship_skipped=data.get("relationship_skipped"))


def clips(d):
    syn=d.get("synthesis",{})
    return dict(state=syn.get("state"), results=[subset(m,"position duration_ms model reason") for m in syn.get("results",[])],
        calls=[dict(position=k, **subset(v,"call_id started_at elapsed_ms target_style model outcome ended provider_code billed_chars duration_ms reason"))
               for k,v in syn.get("calls",{}).items()])


async def messages(db, a, g):
    query = select(ConversationLog, ChatVoiceMessage).outerjoin(ChatVoiceMessage, and_(
        ChatVoiceMessage.user_id==a.user_id, ChatVoiceMessage.conversation_id==ConversationLog.id,
        ChatVoiceMessage.role==ConversationLog.role)).where(ConversationLog.user_id==a.user_id)
    owned = ConversationLog.id.in_(select(ChatGenerationMessage.conversation_id).where(
        ChatGenerationMessage.generation_id==g.generation_id,ChatGenerationMessage.user_id==a.user_id))
    if g.round_id:
        owned = owned | ((ConversationLog.round_id==g.round_id) & (ConversationLog.role=="assistant"))
    return [dict(id=m.id,role=m.role,type=m.message_type,at=stamp(m.created_at),read=m.reply_is_read,
                 duration_ms=v.duration_ms if v else None,heard=bool(v.heard_at) if v and m.role=="assistant" else None,
                 viewed=bool(v.transcript_viewed_at) if v else None,
                 playable=bool(v and v.availability=="available" and v.cleanup_status=="none"))
            for m,v in await db.execute(query.where(owned).order_by(ConversationLog.sort_seq))]


async def detail(db, gid, role):
    target = await db.get(Attempt,gid)
    if not target:
        raise HTTPException(404,"记录不存在")
    tech = role == "tech_ops"
    query = {"generation": gid} if tech else {"group": target.group_id}
    entries = await evidence(db,query)
    result=[]
    if not tech:
        eligible = await eligibility(db,target.user_id)
        current = await read_listening(db,target.user_id,now=datetime.utcnow())
    for row,a,g in entries:
        d = a.delivery or {}
        original = await timing.original_attempt(db,a)
        snapshot = timing.snapshot(a,g,original,await db.get(Gen,original.generation_id) if original else None)
        if tech:
            if not fault(row):
                raise HTTPException(404,"记录不存在")
            result.append(dict(**technical(row), durations=snapshot["durations"], missing=snapshot["missing"],
                               synthesis=clips(d)))
            continue
        inp, arr = d.get("input"), d.get("arrangement")
        t=d.get("targets",{})
        final=d.get("final",{})
        matched = {x["ref"]: x for x in final.get("targets",[])}
        targets=[dict(**subset(v,"ref message_id span kind draft_positions source_message_id source_span matched"),
                      positions=(arr or {}).get("target_map",{}).get(v["ref"]),
                      **subset(matched.get(v["ref"]),"message_ids complete")) for v in t.get("items",[])]
        q=await db.get(ChatResendQuota,(a.user_id,a.anchor_sort_seq))
        remaining=max(0,2-q.accepted_count) if q and q.expires_at>datetime.utcnow() else 2
        ev = d.get("listening",{})
        event_id = ev.get("event_id") or d.get("listening_event_id")
        event = await db.get(ChatVoiceListening,event_id) if event_id else None
        zone=None
        if event and event.user_id==a.user_id:
            zone={k:getattr(event,k) for k in ("action","time_kind","action_id","time_id","sources","timezone_name",
                    "timezone_source","applied","outcome","action_order","basis_order")}
            zone.update({k:stamp(getattr(event,k)) for k in ("action_at","time_at","starts_at","expires_at")})
            zone["active"]=current.restricted and current.event_id==event.id
        actual=eligible.get("group_id")==a.group_id and eligible.get("group_version")==str(g.state_revision)
        prompt = {k:v for k,v in d.get("model",[]) if (k in ENUMS and v in ENUMS[k]) or
                  (k=="need_voice_processing" and type(v) is bool)}
        output=await messages(db,a,g)
        result.append(dict(**row,origin=a.origin, timing=snapshot, messages=output, targets_detail=targets,
            nodes=dict(
                input=inp,
                step5=dict(**prompt,issues=d.get("issues"),requirement=a.requirement,draft_count=d.get("draft_count"),
                           listening=ev,restriction=zone) if "model" in d else None,
                validation=dict(permission=d.get("permission"),restricted=d.get("restricted"),match_status=t.get("status"),
                    pending=len(eligible["pending_message_ids"]) if "pending_message_ids" in eligible else None,
                    remaining=remaining,can_retry=bool(actual and eligible["can_resend"]),
                    denied=eligible.get("retry_denied_reason") if actual else "not_current"),
                processing=dict(**subset(d.get("processing"),"path reason calls"),source=(arr or {}).get("source"),
                        outcome=(arr or {}).get("reason"),items=[subset(x,"type style") for x in (arr or {}).get("items",[])])
                        if d.get("processing") or arr else None,
                delivery=dict(**clips(d),items=final.get("items"),notice=final.get("listening_unconfirmed")),
                memory=sanitized_memory(d.get("memory")))))
    return {"attempts":result,"technical":tech}


async def unsubmitted(db, params):
    start,stop=dates(params)
    q=select(ChatSendIntent).where(ChatSendIntent.accepted_generation_id.is_(None))
    if start:
        q=q.where(ChatSendIntent.prepared_at>=start)
    if stop:
        q=q.where(ChatSendIntent.prepared_at<stop)
    return [dict(user=i.user_id, prepared=stamp(i.prepared_at), abandoned=stamp(i.abandoned_at),
                 state="abandoned" if i.abandoned_at else "abandon_pending" if i.abandon_requested_at else "unknown")
            for i in await db.scalars(q.order_by(ChatSendIntent.prepared_at.desc()).limit(100))]
