"""判断由 Step5 提出。服务端只在核对本人、新发原文、顺序与时间后改变状态。"""
from dataclasses import dataclass, replace
from datetime import time, timedelta
import re

from sqlalchemy import select

from backend.models import ChatGroupAttempt, ChatVoiceListening, ConversationLog
from backend.models.chat_lifecycle import ChatGenerationMessage
from backend.services import chat_lifecycle as life
from backend.services.chat_voice_listening import Timing, apply_listening, read_listening
from backend.services.chat_voice_origin import group_origins
from backend.services.chat_voice_reply import (
    Permission, Requirement, Targets, permit, reference_id, save_permission, valid_span, verify_requirement,
)
from backend.services.chat_voice_targets import match_targets
from backend.services.chat_voice_history import revalidate


@dataclass(frozen=True)
class Decision:
    request: Requirement
    targets: Targets
    permission: Permission
    listening: dict


# 仅核实模型已指出的原句。单个“开会”“语音”“听”都不足以触发动作。
_DISABLE = re.compile(r"(?:不方便|没法|不便|不能|不适合|无法|不想)(?:再)?(?:收)?听|"
                      r"(?:别|不要|不许|停止|暂停|不用)(?:再|给我)?(?:发|回|用|播放)(?:给我)?语音|"
                      r"(?:暂时|接下来|现在|先)(?:只|都)?(?:打字|用文字|发文字)|禁听")
_RESTORE = re.compile(r"(?<![不没无未])(?:能|可以|方便)(?:收)?听(?:语音)?了?|"
                      r"恢复(?:收听|语音)|解除(?:限制|禁听)|戴上耳机了|"
                      r"(?:现在|已经)(?:能|可以)(?:发|用)语音了")
_NON_ACTION = re.compile(r"(?:他|她|别人|朋友|同事|对方|有人|你)(?:也|刚|曾)?(?:说|要求|让|告诉|问|叫)|"
                         r"(?:昨天|上周|上次|过去|以前|之前我|那时候|如果|假如|转述|复述|举例|比如|朗读|逐字读|读出|翻译|模拟)|"
                         r"(?:能否|是不是|可不可以|能不能|[吗呢]？|[?？]$)")
_SINGLE = re.compile(r"(?:只限|仅限|就|仅)?这(?:条|次|一条|一轮)|本轮")
_NUM = r"(?:[0-9]{1,6}|[零〇一二两三四五六七八九十百千]{1,8})"
_DURATION = re.compile(rf"(?P<amount>{_NUM}|半)个?(?P<unit>小时|钟头|分钟|分|天|秒钟|秒)(?P<half>半)?")
_UNTIL = re.compile(rf"(?P<daytime>凌晨|早上|上午|中午|下午|傍晚|晚上)?(?P<hour>{_NUM})"
                    rf"(?:[：:](?P<minute>[0-9]{{1,2}})|[点时](?:(?P<mins>{_NUM})分?|(?P<half>半))?)")
_ZONE = {"北京":"Asia/Shanghai","上海":"Asia/Shanghai","东京":"Asia/Tokyo","日本":"Asia/Tokyo",
         "伦敦":"Europe/London","纽约":"America/New_York","洛杉矶":"America/Los_Angeles",
         "巴黎":"Europe/Paris","香港":"Asia/Hong_Kong","新加坡":"Asia/Singapore",
         "UTC":"UTC","世界协调":"UTC","协调世界":"UTC"}
_CORRECTION = re.compile(r"(?:改为|改成|改到|改一下|只需|只要|只用|缩短|提前|从现在起|从现在开始)")
_FROM_NOW = re.compile("从现在起|从现在开始|从现在算")


def number(text):
    if text.isascii() and text.isdigit():
        return int(text)
    if text=="半":
        return .5
    total, digit, last = 0, None, 10000
    for ch in text.replace("两","二").replace("〇","零"):
        if ch in "十百千":
            unit = {"十":10,"百":100,"千":1000}[ch]
            if unit>=last:
                raise ValueError
            total += (digit if digit is not None else 1)*unit
            digit, last = None, unit
        else:
            if digit not in (None,0):
                raise ValueError
            digit = "零一二三四五六七八九".index(ch)
    return total + (digit or 0)


def parse_time(kind, source, words, sentence):
    """时间必须来自所指原文。不得把整句中的其他数字当作时长。"""
    if re.search(r"明天|后天|昨天|下周|下(?:个)?月|[0-9]+月[0-9]+日|[+-]\d|[0-9]\.[0-9]",sentence):
        return None
    zones = {zone for key,zone in _ZONE.items() if key+"时间" in sentence or key=="UTC" and key in sentence}
    if len(zones)>1 or ("时间" in sentence and not zones and re.search(r"[\u4e00-\u9fa5]{2}时间",sentence)):
        return None
    zone = next(iter(zones),None)
    correction = bool(_CORRECTION.search(sentence))
    try:
        if kind=="duration":
            matches = list(_DURATION.finditer(words))
            if len(matches)!=1:
                return None
            m = matches[0]
            amount = number(m["amount"]) + (.5 if m["half"] else 0)
            if amount<=0:
                return None
            factor = {"分钟":60,"分":60,"秒":1,"秒钟":1,"小时":3600,"钟头":3600,"天":86400}
            delta = timedelta(seconds=amount*factor[m["unit"]])
            source.accepted_at + delta  # 先核实可表示的期限，不按天截断。
            return Timing(source,duration=delta,explicit_zone=zone,correction=correction,
                          from_now=bool(_FROM_NOW.search(sentence)))
        if kind=="until":
            matches = list(_UNTIL.finditer(words))
            if len(matches)!=1:
                return None
            m = matches[0]
            hour = number(m["hour"])
            minute = 30 if m["half"] else number(m["minute"] or m["mins"] or "0")
            if m["daytime"] in ("下午","晚上","傍晚","中午") and hour<12:
                hour += 12
            if m["daytime"]=="凌晨" and hour==12:
                hour = 0
            return Timing(source,until=time(hour,minute),explicit_zone=zone,correction=correction)
    except (ValueError,OverflowError,TypeError):
        return None
    return None


def _source(inputs, checked, prefix):
    mid = reference_id(checked.get(prefix+"_message_id"))
    span = checked.get(prefix+"_span")
    if type(mid) is not int or mid not in inputs or not valid_span(span):
        return None,"invalid_reference"
    row = inputs[mid]
    if not row.origin:
        return None,"unverified"
    source, reason = row.origin.evidence(row.body,*span)
    if not source:
        return None,reason
    if _NON_ACTION.search(row.body):
        return None,"reported_or_hypothetical"
    return source,reason


def _action(words):
    if _NON_ACTION.search(words):
        return None
    if _SINGLE.search(words) and not re.search("接下来|以后|暂时|小时|分钟|点前",words):
        return None
    candidates = [(match.start(),kind) for pattern,kind in ((_DISABLE,"disable"),(_RESTORE,"restore"))
                  for match in pattern.finditer(words)]
    return max(candidates)[1] if candidates else None


def _later_change(inputs, trigger, action):
    for item in inputs.values():
        origin = item.origin
        if not origin or origin.reason!="verified" or origin.order<trigger.order:
            continue
        start = trigger.span[1] if item.id==trigger.message_id else 0
        later = item.body[start:]
        for part in re.finditer(r"[^，。！？,\n]+",later):
            other = _action(part[0])
            if other and other!=action and not _NON_ACTION.search(item.body) and origin.evidence(
                    item.body, start+part.start(), start+part.end())[0]:
                return True
    return False


def verify_action(inputs, checked):
    action = checked.get("listening_state_action")
    if action=="keep" and not checked.fields.keys() & {"trigger_message_id","trigger_span","time_message_id","time_span","time_kind"}:
        return None,None,"keep","none"
    if action not in ("disable","restore") or checked.unsafe_structure:
        return None,None,"invalid_action","none"
    trigger, reason = _source(inputs,checked,"trigger")
    if not trigger:
        return None,None,reason,"none"
    original = inputs[trigger.message_id].body
    clause = original[slice(*trigger.span)]
    if (_action(clause)!=action or _action(original)!=action
            or _later_change(inputs,trigger,action)):
        return None,None,"action_mismatch","none"
    if action=="restore":
        if checked.fields.keys() & {"time_kind","time_span","time_message_id"}:
            return None,None,"invalid_restore","none"
        return trigger,None,"verified","none"
    kind = checked.get("time_kind")
    if kind=="default" and not checked.fields.keys() & {"time_span","time_message_id"}:
        return trigger,None,"verified","default"
    when, reason = _source(inputs,checked,"time")
    if not when:
        return trigger,None,"verified",reason
    if when.order<trigger.order or when.accepted_at<trigger.accepted_at:
        return trigger,None,"verified","out_of_order"
    body = inputs[when.message_id].body
    words = body[slice(*when.span)]
    pattern = _DURATION if kind=="duration" else _UNTIL
    if when.message_id!=trigger.message_id:
        # 只补时间可指回同组动作，带其他事项的时长不能自动套到禁听上。
        outside = pattern.sub("",body)
        for zone in _ZONE:
            outside = outside.replace(zone+"时间","")
        rest = re.sub(r"[\s，。！、,]|从现在(?:起|开始|算)|改为|改成|改到|只需|只用|只要|那就|到|截止|为止|禁听|吧|就好|今天","",outside)
        if rest or any(_action(m.body) for m in inputs.values() if m.origin
                       and trigger.order<m.origin.order<when.order and m.origin.reason=="verified"):
            return trigger,None,"verified","unrelated_time"
    # “十二小时”中的“二小时”没有独立的时间含义。
    if not any(when.span[0]<=match.start() and match.end()<=when.span[1]
               for match in pattern.finditer(body)):
        return trigger,None,"verified","invalid_time"
    timing = parse_time(kind,when,words,body)
    return trigger,timing,"verified",kind if timing else "invalid_time"


def verified_duration_claim(words, turn, checked, outcome):
    """只核对回复所承诺的时长，不根据回复设置或延长实际限制。"""
    if not _DURATION.search(words):
        return True
    if outcome!="applied":
        return False
    trigger,timing,_,kind = verify_action({m.id:m for m in turn.inputs},checked)
    if not trigger or kind!="duration" or not timing:
        return False
    claimed = parse_time("duration",trigger,words,words)
    return bool(claimed and claimed.duration==timing.duration)


async def _settle(db, uid, turn, checked, now, account_zone):
    inputs = {item.id:item for item in turn.inputs}
    trigger,timing,reason,time_reason = verify_action(inputs,checked)
    proof = {"action":reason, "time":time_reason,
             "outcome":"none" if reason=="keep" else "unconfirmed"}
    if not trigger:
        return proof
    action = checked.get("listening_state_action")
    previous = await db.scalar(select(ChatVoiceListening).where(ChatVoiceListening.user_id==uid,
        ChatVoiceListening.action_id==trigger.message_id).order_by(ChatVoiceListening.id.desc()).limit(1))
    if previous:
        if previous.group_ref!=turn.group_id or action!=previous.action:
            return {**proof, "action":"already_processed"}
        if not timing and time_reason not in ("none","default"):
            return {**proof,"action":"already_processed","event_id":previous.id}
        if not timing or timing.source.order<=previous.basis_order:
            return {**proof,"action":"already_processed","outcome":"unchanged","event_id":previous.id}
    event = await apply_listening(db, uid, turn.group_id, action, trigger, timing, now=now, account_zone=account_zone)
    proof["event_id"] = event.id
    if event.applied:
        proof["outcome"] = ("default_applied" if event.time_kind=="default" and time_reason!="default"
                            else "applied")
    elif event.outcome in ("expired","ignored","stale"):
        proof["outcome"] = "unchanged"
    return proof


@life.retry_deadlocks
async def authorize(sessions, handle, plan, checked, *, safe, account_zone=None, clock=None):
    """单独提交已确认的动作。合成、主回复提交或后续失败均不能回滚这笔决定。"""
    turn = plan.turn
    gid, uid = handle.generation_id,handle.user_id
    async with sessions.begin() as db:
        state = await life.lock_user(db,uid)
        gen = await life.locked_generation(db,uid,gid)
        now = await life.db_now(db)
        if not life.owns(state,gen,handle,now) or gen.phase!="running":
            raise life.LostOwnership()
        attempt = await db.get(ChatGroupAttempt,gid,with_for_update=True)
        if (not attempt or attempt.user_id!=uid or attempt.group_id!=turn.group_id
                or attempt.closed_by_generation_id or attempt.delivery is not None):
            raise life.LostOwnership()
        rows = (await db.execute(select(ConversationLog.id,ConversationLog.content,ConversationLog.message_type)
            .join(ChatGenerationMessage,ChatGenerationMessage.conversation_id==ConversationLog.id)
            .where(ConversationLog.user_id==uid,ConversationLog.role=="user",
                   ChatGenerationMessage.generation_id==gid,ChatGenerationMessage.user_id==uid,
                   ChatGenerationMessage.in_prompt.is_(True)).order_by(ChatGenerationMessage.ordinal))).all()
        if [tuple(r) for r in rows]!=[(m.id,m.body,m.message_type) for m in turn.inputs]:
            raise life.LostOwnership()
        origins = await group_origins(db,uid,gid)
        if any(origins.get(m.id)!=m.origin for m in turn.inputs):
            raise life.LostOwnership()
        turn = replace(turn,inherited=attempt.requirement)
        plan = replace(plan,turn=turn)
        now = clock() if clock else now
        if checked.business is not None and safe:
            evidence = await _settle(db,uid,turn,checked,now,account_zone)
        else:
            evidence = {"action":"not_checked","time":"none","outcome":"unconfirmed"}
        listening = await read_listening(db,uid,now=now)
        request = verify_requirement(plan,checked)
        targets = await revalidate(db,uid,plan,match_targets(plan,checked))
        permission = permit(checked,request,targets,plan=plan,capability=turn.capability,
            restricted=listening.restricted,safe=safe,budget_closed=plan.budget_closed,
            action_failed=evidence["outcome"]=="unconfirmed")
        save_permission(attempt,checked,request,targets,permission,listening=listening,evidence=evidence)
        members = await db.execute(select(ChatGenerationMessage.conversation_id,ChatGenerationMessage.ordinal,
                                           ChatGenerationMessage.in_prompt,ConversationLog.sort_seq)
            .join(ConversationLog,ConversationLog.id==ChatGenerationMessage.conversation_id)
            .where(ChatGenerationMessage.generation_id==gid,ChatGenerationMessage.user_id==uid,
                   ConversationLog.user_id==uid).order_by(ChatGenerationMessage.ordinal))
        attempt.delivery = {**attempt.delivery, "draft_count": len(checked.business.messages) if checked.business else None,
                            "input": {**plan.audit(), "members": [
            dict(id=mid, ordinal=n, included=bool(included), sort_seq=str(seq))
            for mid,n,included,seq in members]}}
        await db.flush()
        if not life.owns(state,gen,handle,await life.db_now(db)):
            raise life.LostOwnership()
    return Decision(request,targets,permission,evidence)
