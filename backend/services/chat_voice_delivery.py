"""按位置一次结算。所有变更与既有聊天成功 CAS 共用同一个事务。"""
from dataclasses import asdict, dataclass, field
import logging

from backend.models import ChatGroupAttempt, ChatVoiceMessage
from backend.services import chat_lifecycle as life, chat_voice_synthesis as synth
from backend.services.chat_voice_arrangement import _confirm, _locations, Rejected
from backend.services.chat_voice_history import still_readable
from backend.services.chat_voice_reply import TECHNICAL
from backend.services.chat_voice_timing import mark

log = logging.getLogger(__name__)
FALLBACK = TECHNICAL | {"provider_error","timeout_unknown","missing_end","invalid_response",
    "incomplete_audio","undecodable","invalid_format","silent","decoder_unavailable","authorization_failed",
    "storage_failed","late","misread","too_long","round_limit","enhancement_unavailable","style_unsupported",
    "unavailable","timeout","http_error","connection_error"}


@dataclass(frozen=True)
class Delivered:
    type: str
    content: str = field(repr=False)
    reason: str | None = None
    clip: synth.Clip | None = None


class Refused(Exception):
    """可控的业务终态，只允许写正式状态，不得写一部分回复。"""


def invalid():
    log.error("chat_voice_delivery_evidence_invalid")
    raise Refused("invalid_delivery")


def pending_assets(row, linked=()):
    """仅登记清理。由清理任务二次核引用。关联成功后对象键只保留在正式媒体表。"""
    data = row.delivery or {}
    stage = data.get("synthesis")
    if not stage:
        return
    pending = {n:{**ref,"state":"cleanup_pending"} for n,ref in stage["assets"].items()
               if ref["audio_id"] not in linked}
    row.delivery = {**data,"synthesis":{**stage,"state":"closed","assets":pending}}


async def reject(db,gen,detail=None):
    row = await db.get(ChatGroupAttempt,gen.generation_id,with_for_update=True)
    if row and row.user_id==gen.user_id:
        from backend.services.chat_voice_terminal import classify
        data = row.delivery or {}
        row.delivery = {**data,"terminal":classify(gen.reason,data,detail)}
        if detail:
            row.delivery = {**row.delivery,"failure":detail}
        pending_assets(row)


@dataclass(frozen=True)
class Delivery:
    attempt: synth.Attempt
    checked: object = field(repr=False)
    clips: tuple[synth.Clip,...]
    safe: bool

    async def resolve(self,db,handle,messages):
        a = self.attempt
        plan,decision,arr = a.plan,a.decision,a.arrangement
        uid = handle.user_id
        row = await db.get(ChatGroupAttempt,handle.generation_id,with_for_update=True,populate_existing=True)
        if (not row or row.closed_by_generation_id or row.user_id!=uid or row.group_id!=plan.turn.group_id
                or handle!=a.handle):
            raise life.LostOwnership()
        data = row.delivery or {}
        if (tuple(messages)!=arr.items or data.get("arrangement")!=arr.record()
                or data.get("permission")!=asdict(decision.permission)
                or row.requirement!=decision.request.record() or data.get("listening")!=decision.listening
                or data.get("final") or not 1<=len(arr.items)<=5):
            invalid()
        if not self.safe or any(c.reason=="safety_rejected" for c in self.clips):
            raise Refused("content_blocked")
        permission = decision.permission
        if permission.route in ("status","failed") or decision.request.voice_request=="conflict":
            raise Refused(permission.reason)
        if not await still_readable(db,uid,plan,decision.targets):
            raise Refused("history_unresolved")
        try:
            _locations(plan,decision,arr.items,dict(arr.target_map))
        except Rejected:
            raise Refused("verbatim_mismatch") from None
        try:
            _confirm(plan,arr.items,self.checked,decision,dict(arr.target_map))
        except Rejected as error:
            raise Refused(str(error)) from None
        has_voice = any(m.type=="voice" for m in arr.items)
        if not has_voice:
            if (self.clips or not (permission.text_allowed or arr.technical in FALLBACK)
                    or arr.technical and arr.technical not in FALLBACK
                    or permission.route=="d3" and arr.technical!=permission.reason):
                invalid()
            if arr.technical and decision.request.voice_request=="voice_only":
                from backend.services.chat_voice_listening import read_listening
                if (await read_listening(db,uid)).restricted:
                    raise Refused("conflict")
            return row,tuple(Delivered("text",m.content,arr.technical) for m in arr.items)
        stage = data.get("synthesis",{})
        if (not permission.voice or arr.technical or stage.get("state")!="sealed"
                or [c.record() for c in self.clips]!=stage.get("results")
                or len(self.clips)!=len(arr.items)
                or [c.position for c in self.clips]!=list(range(1,len(arr.items)+1))):
            invalid()
        current = await synth.current_capability(db,uid,plan.turn,row)
        denied = current.reply_reason
        if denied=="restricted" and not permission.text_allowed:
            raise Refused("conflict")
        if denied=="restricted":
            row.delivery={**row.delivery,"restricted_at_commit":True}
        output, linked, total = [], set(), 0
        for m,clip in zip(arr.items,self.clips,strict=True):
            if m.type=="text":
                if not permission.text_allowed or clip.reason!="text" or clip.audio:
                    invalid()
                output.append(Delivered("text",m.content))
                continue
            if clip.reason=="history_unresolved":
                raise Refused(clip.reason)
            if clip.reason=="success":
                ref = clip.audio
                asset = stage["assets"].get(str(clip.position))
                if (not ref or ref.role!="assistant" or ref.audio_id in linked
                        or asset!={**asdict(ref),"state":"unbound"}
                        or type(clip.duration_ms) is not int or not 0<clip.duration_ms<=30000
                        or not plan.turn.capability.voice or stage.get("voice_version")!=plan.turn.capability.voice.voice_version
                        or clip.model not in (synth.EXPRESSIVE,synth.STANDARD)):
                    invalid()
                linked.add(ref.audio_id)
                total += clip.duration_ms
                if total>60000:
                    invalid()
                if not denied:
                    output.append(Delivered("voice",m.content,clip=clip))
                    continue
            elif clip.audio:
                invalid()
            failure = denied or clip.reason
            if failure=="restricted":
                if not permission.text_allowed:
                    raise Refused("conflict")
                # 有效禁听按当轮正常文字许可处理，不统计为技术回退。
                output.append(Delivered("text",m.content))
            elif failure in FALLBACK:
                output.append(Delivered("text",m.content,failure))
            else:
                invalid()
        return row,tuple(output)

    def link(self,db,row,messages,rows):
        a = self.attempt
        details, linked = [], set()
        for position,(m,entry) in enumerate(zip(messages,rows,strict=True),1):
            if m.reason:
                mark(f"fallback_{position}")
            if m.type=="voice":
                clip = m.clip
                db.add(ChatVoiceMessage(user_id=row.user_id,conversation_id=entry.id,
                    duration_ms=clip.duration_ms,source=clip.model,
                    voice_version=a.plan.turn.capability.voice.voice_version,**asdict(clip.audio)))
                linked.add(clip.audio.audio_id)
            details.append(dict(position=position,message_id=entry.id,type=m.type,fallback=m.reason,
                                duration_ms=m.clip.duration_ms if m.clip else None))
        targets = []
        positions = dict(a.arrangement.target_map)
        for t in a.decision.targets.items:
            ids = positions.get(t.ref,())
            targets.append(dict(ref=t.ref,positions=list(ids),message_ids=[rows[n-1].id for n in ids],
                                matched=t.matched,complete=bool(t.matched and ids and
                                    all(messages[n-1].type=="voice" for n in ids))))
        complete = sum(t["complete"] for t in targets)
        mode = a.decision.request.voice_request
        if a.decision.targets.status=="unverified":
            satisfied = False
        elif mode=="voice_only":
            satisfied = all(m.type=="voice" for m in messages) and complete==len(targets)
        elif targets:
            satisfied = a.decision.targets.status=="verified" and complete==len(targets)
        else:
            satisfied = any(m.type=="voice" for m in messages)
        outcome = dict(items=details,targets=targets,complete_targets=complete,
                       voice_satisfied=satisfied if mode in ("prefer_voice","voice_only") else None,
                       listening_unconfirmed=a.decision.listening.get("outcome")=="unconfirmed")
        pending_assets(row,linked)
        row.delivery = {**row.delivery,"final":outcome}


async def prepare(sessions,handle,plan,checked,decision,arrangement,safety):
    attempt = synth.Attempt(sessions,handle,plan,decision,arrangement)
    clips = ()
    if any(m.type=="voice" for m in arrangement.items):
        clips = await synth.synthesize(attempt)
    safe, _ = await safety(arrangement.items)
    return Delivery(attempt,checked,clips,safe)
