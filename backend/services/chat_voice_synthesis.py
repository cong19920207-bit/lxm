"""普通聊天合成。只有已领取整轮的执行者能开始合成，所有位置共享绝对时间预算。"""
import asyncio
from backend.services import chat_voice_usage as meter
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from time import monotonic
from uuid import uuid4

from backend.models import ChatGroupAttempt
from backend.services import chat_lifecycle as life, chat_voice_admin as admin
from backend.services.chat_voice_arrangement import final_script
from backend.services.chat_voice_capabilities import (
    ChatContext, EXPRESSIVE, STANDARD, decide, recheck_output, runtime_view,
)
from backend.services.chat_voice_history import still_readable
from backend.services.chat_voice_listening import read_listening
from backend.services.chat_voice_storage import StoredAudio, VoiceStorage
from backend.services.chat_voice_tts import ChatTTS
from backend.services.chat_voice_timing import mark

_CAN_DOWNGRADE = frozenset({"enhancement_unavailable","style_unsupported","silent","undecodable",
                            "invalid_format","incomplete_audio"})


@dataclass(frozen=True)
class Clip:
    position: int
    reason: str
    duration_ms: int | None = None
    audio: StoredAudio | None = field(default=None,repr=False)
    model: str | None = None

    def record(self):
        return dict(position=self.position,reason=self.reason,duration_ms=self.duration_ms,
                    audio_id=self.audio.audio_id if self.audio else None,model=self.model)


def ordered_limits(clips):
    total = 0
    for clip in clips:
        if clip.reason=="success":
            ms = clip.duration_ms
            if type(ms) is not int or ms<=0 or not clip.audio:
                raise ValueError("unverified_audio")
            if ms>30000 or total+ms>60000:
                clip = replace(clip,reason="too_long" if ms>30000 else "round_limit",audio=None)
            else:
                total += ms
        yield clip


async def current_capability(db,uid,turn,attempt):
    """提交和合成均用锁定读。只能收窄冻结时的音色、应用和增强范围。"""
    locked = turn.capability
    if not locked.can_reply or not locked.voice or not locked.tts:
        return replace(locked,reply_reason=locked.reply_reason or "voice_unverified")
    if (await read_listening(db,uid)).restricted:
        return replace(locked,reply_reason="restricted")
    pub = (await admin.state(db,lock=True)).live
    playback = attempt.playback or {}
    if (pub.config.environment!=admin.environment() or playback.get("terminal")!=turn.terminal
            or attempt.channel!="h5" or turn.terminal not in admin.TERMINALS):
        return replace(locked,reply_reason="authorization_lost")
    context = ChatContext(uid,turn.terminal,True,False,playback.get("can_play") is True,False,False)
    proofs, _ = await admin.evidence_set(db,pub,lock=True)
    return recheck_output(locked,decide(runtime_view(pub),context,proofs[turn.terminal]),still_authorized=pub.voice==locked.voice)


def usage_record(result):
    return dict(call_id=result.call_id,started_at=life.iso(result.started_at),elapsed_ms=result.elapsed_ms,
                target_style=result.target_style,model=result.model,outcome=result.outcome,ended=result.ended,
                provider_code=result.provider_code,billed_chars=result.billed_chars,duration_ms=result.duration_ms)


class Attempt:
    """审计和临时对象仅保存在本代内部记录中。晚到用量可以补记，不能重新打开计划。"""

    def __init__(self,sessions,handle,plan,decision,arrangement):
        self.sessions, self.handle = sessions,handle
        self.plan,self.decision,self.arrangement = plan,decision,arrangement

    async def _lock(self,db,*,owner=True):
        h = self.handle
        state = await life.lock_user(db,h.user_id)
        gen = await life.locked_generation(db,h.user_id,h.generation_id)
        if owner and (not life.owns(state,gen,h,await life.db_now(db)) or gen.phase!="running"):
            raise life.LostOwnership()
        row = await db.get(ChatGroupAttempt,h.generation_id,with_for_update=True,populate_existing=True)
        if not row or row.user_id!=h.user_id or row.group_id!=self.plan.turn.group_id:
            raise life.LostOwnership()
        return row

    @life.retry_deadlocks
    async def claim(self):
        async with self.sessions.begin() as db:
            row = await self._lock(db)
            data = row.delivery or {}
            if (data.get("arrangement")!=self.arrangement.record() or row.closed_by_generation_id
                    or data.get("permission")!=asdict(self.decision.permission)
                    or not self.decision.permission.voice or "synthesis" in data):
                raise life.LostOwnership()
            voice = self.plan.turn.capability.voice
            row.delivery = {**data,"synthesis":dict(state="running",calls={},assets={},results=[],
                voice_version=voice.voice_version if voice else None)}

    @life.retry_deadlocks
    async def guard(self,position,index):
        async with self.sessions.begin() as db:
            row = await self._lock(db)
            stage = row.delivery["synthesis"]
            key = f"{position}.{index}"
            if stage["state"]!="running" or key in stage["calls"]:
                raise life.LostOwnership()
            if not await still_readable(db,self.handle.user_id,self.plan,self.decision.targets):
                return None,"history_unresolved"
            cap = await current_capability(db,self.handle.user_id,self.plan.turn,row)
            if not cap.can_reply:
                return None,cap.reply_reason
            calls = {**stage["calls"],key:dict(outcome="reserved")}
            row.delivery = {**row.delivery,"synthesis":{**stage,"calls":calls}}
            return cap,None

    @life.retry_deadlocks
    async def meter(self,position,index,value):
        async with self.sessions.begin() as db:
            row = await self._lock(db,owner=False)
            stage = row.delivery["synthesis"]
            key = f"{position}.{index}"
            prior = stage["calls"].get(key)
            if prior and prior["outcome"]=="reserved":
                if value.get("call_id"):
                    env = self.plan.turn.capability.tts.environment
                    await meter.record(db,meter.entry(env,"tts",row.generation_id,value))
                calls = {**stage["calls"],key:value}
                row.delivery = {**row.delivery,"synthesis":{**stage,"calls":calls}}

    @life.retry_deadlocks
    async def reserve(self,position,ref):
        async with self.sessions.begin() as db:
            row = await self._lock(db)
            stage = row.delivery["synthesis"]
            if stage["state"]!="running" or str(position) in stage["assets"]:
                raise life.LostOwnership()
            assets = {**stage["assets"],str(position):{**asdict(ref),"state":"unbound"}}
            row.delivery = {**row.delivery,"synthesis":{**stage,"assets":assets}}

    @life.retry_deadlocks
    async def seal(self,clips):
        async with self.sessions.begin() as db:
            row = await self._lock(db)
            stage = row.delivery["synthesis"]
            if stage["state"]!="running":
                raise life.LostOwnership()
            row.delivery = {**row.delivery,"synthesis":{**stage,"state":"sealed",
                            "results":[c.record() for c in clips]}}


def verified(result):
    # 独立适配器仅在供应商正常结束并经本地 MP3 解码、非静音检查后返回 success。
    if result.outcome!="success":
        return result.outcome
    if (not result.ended or result.provider_code!=20000000 or not result.audio
            or type(result.duration_ms) is not int or result.duration_ms<=0):
        return "incomplete_audio"
    if result.duration_ms>30000:
        return "too_long"
    return "success"


async def synthesize(attempt, *, client=None, storage=None, clock=datetime.utcnow,
                     timer=monotonic, misread=None):
    """每个气泡独立并发。超时没有新预算，结束顺序不改变气泡顺序。"""
    limit = min(clock()+timedelta(seconds=12),attempt.handle.deadline_at-timedelta(seconds=5))
    end = timer()+min(12.,(limit-clock()).total_seconds())
    closed = False
    def left():
        return 0. if closed else min(end-timer(),(limit-clock()).total_seconds())

    client = client or ChatTTS()
    await attempt.claim()

    async def one(position,item):
        if item.type=="text":
            return Clip(position,"text")
        if left()<=0:
            return Clip(position,"insufficient_time")
        script = final_script(attempt.plan,attempt.decision,attempt.arrangement,position)
        allowed = attempt.plan.turn.capability
        for index in (1,2):
            if left()<=0:
                return Clip(position,"insufficient_time")
            current, denied = await attempt.guard(position,index)
            if denied:
                return Clip(position,denied)
            allowed = recheck_output(allowed,current,still_authorized=current.voice==allowed.voice)
            if index==2:
                allowed = replace(allowed,styles=frozenset())
            remaining = left()
            if remaining<=0 or not allowed.can_reply:
                reason = allowed.reply_reason or "insufficient_time"
                await attempt.meter(position,index,dict(outcome="not_sent",reason=reason))
                return Clip(position,reason)
            model = EXPRESSIVE if item.speech_style in allowed.styles else STANDARD
            started = datetime.utcnow()
            mark(f"tts_{position}_{index}_start")
            try:
                async with asyncio.timeout(remaining):
                    result = await client.synthesize(allowed,script,item.speech_style,timeout=remaining)
            except ValueError:
                await attempt.meter(position,index,dict(outcome="not_sent",reason="authorization_lost"))
                return Clip(position,"authorization_lost")
            except (TimeoutError,asyncio.CancelledError) as exc:
                reason = "timeout_unknown"
                await attempt.meter(position,index,dict(outcome=reason,model=model,call_id=str(uuid4()),
                    started_at=life.iso(started)))
                if isinstance(exc,asyncio.CancelledError):
                    raise
                return Clip(position,reason)
            finally:
                mark(f"tts_{position}_{index}_end")
            reason = verified(result)
            await attempt.meter(position,index,dict(usage_record(result),valid=reason=="success"))
            if reason=="safety_rejected":
                return Clip(position,reason)
            if left()<=0:
                return Clip(position,"late")
            if result.model!=model:
                return Clip(position,"invalid_response")
            if (index==1 and model==EXPRESSIVE and reason in _CAN_DOWNGRADE and result.ended):
                continue
            if reason!="success":
                return Clip(position,reason,result.duration_ms)
            if misread and misread(position,result):
                return Clip(position,"misread")
            try:
                store = storage or VoiceStorage.configured(allowed.tts.environment)
                mark(f"save_{position}_start")
                ref = store.reserve("assistant",result.audio)
                await attempt.reserve(position,ref)
                if left()<=0:
                    return Clip(position,"insufficient_time")
                async with asyncio.timeout(left()):
                    uploaded = await meter.storage_io(getattr(attempt,"sessions",None),store,"upload",
                                                        ref,"assistant",result.audio,reserved=ref)
                if uploaded!=ref or left()<=0:
                    return Clip(position,"storage_failed")
            except life.LostOwnership:
                raise
            except Exception:
                # 预留对象的定位已持久化。清理须先核实正式引用，取消不代表上传一定停止。
                return Clip(position,"storage_failed")
            mark(f"save_{position}_ready")
            return Clip(position,"success",result.duration_ms,ref,model)
        raise AssertionError("unreachable")

    work = [asyncio.create_task(one(n,m)) for n,m in enumerate(attempt.arrangement.items,1)]
    try:
        # 下游忽略取消时也不让迟到任务占用提交预留时间。
        done, pending = await asyncio.wait(work,timeout=max(0.,left()))
        closed = True
        for task in pending:
            task.cancel()
        results = [t.result() if t in done else Clip(n,"timeout_unknown")
                   for n,t in enumerate(work,1)]
        clips = tuple(ordered_limits(results))
        for clip in clips:
            if clip.reason not in ("success", "text"):
                mark(f"fallback_{clip.position}")
        await attempt.seal(clips)
        return clips
    finally:
        closed = True
        for task in work:
            if not task.done():
                task.cancel()
            # If multiple positions failed, result() raised on the first.
            # Observe sibling exceptions without waiting for late providers.
            task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
