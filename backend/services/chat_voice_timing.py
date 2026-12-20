"""独立的等待时间观测。数值为毫秒，阶段时间为 UTC。只使用服务端已确定的身份。"""
import asyncio
from contextvars import ContextVar
from datetime import datetime
import logging
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from backend.models import ChatGroupAttempt, ChatVoiceMessage, ConversationLog
from backend.models.chat_lifecycle import ChatGeneration, ChatGenerationMessage
from backend.services import chat_lifecycle as life
from backend.services.memory_business_guard import guard_business_write

logger = logging.getLogger(__name__)
trace = ContextVar("chat_wait_trace", default=None)
_background = set()
Stamp = Annotated[int, Field(ge=0, le=8640000000000000)]
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Calibrate(Event):
    kind: Literal["clock"]


class Play(Event):
    kind: Literal["play"]
    audio_id: Identifier
    elapsed_ms: int = Field(ge=0, le=60000)


class Action(Event):
    first: Stamp
    t0: Stamp
    source: Literal["text", "release", "limit", "retry_send", "retry_reply"]
    failures: list[Stamp] = Field(default_factory=list, max_length=128)
    pauses: list[Annotated[list[Stamp], Field(min_length=2, max_length=2)]] = Field(default_factory=list, max_length=128)
    server_at_origin: Stamp | None = None
    uncertainty_ms: int | None = Field(default=None, ge=0, le=60000)

    @model_validator(mode="after")
    def ordered(self):
        if (self.first > self.t0 or self.source != "retry_send" and self.first != self.t0
                or (self.uncertainty_ms is None) != (self.server_at_origin is None)):
            raise ValueError("invalid send instant")
        if self.failures != sorted(self.failures) or any(not self.first <= x <= self.t0 for x in self.failures):
            raise ValueError("invalid failed send order")
        end = self.first
        for start, resume in self.pauses:
            if not end <= start <= resume:
                raise ValueError("invalid pause order")
            end = resume
        return self


class Observation(Event):
    kind: Literal["reply"]
    operation: Literal["send", "resend"]
    request_id: str = Field(min_length=1, max_length=128)
    generation_id: Identifier
    clock_id: Identifier
    page: Literal["foreground", "background", "offline", "restored", "clock_error"]
    outcome: Literal["accepted", "unverified", "superseded", "failed", "success"]
    action: Action | None = None
    round_id: Identifier | None = None
    t5: Stamp | None = None
    t6: Stamp | None = None
    voice: Stamp | None = None
    t7: Stamp | None = None
    failure: Stamp | None = None

    @model_validator(mode="after")
    def validate_order(self):
        start = 0
        if self.action:
            if (self.operation == "resend") != (self.action.source == "retry_reply"):
                raise ValueError("invalid action")
            start = max(self.action.t0, self.action.pauses[-1][1] if self.action.pauses else 0)
        if self.outcome == "success":
            if not self.round_id or self.failure is not None or self.t5 is None:
                raise ValueError("missing reply")
            last = self.t5 if self.t6 is None else self.t6
            if (start > self.t5 or self.t5 > last or self.voice is not None and self.voice < last
                    or self.t7 is not None and (self.t6 is None or self.t7 < (self.voice or last))):
                raise ValueError("invalid display order")
        elif any(i is not None for i in (self.round_id, self.t5, self.t6, self.voice, self.t7)):
            raise ValueError("not a delivered reply")
        if self.failure is not None and (self.outcome != "failed" or self.failure < start):
            raise ValueError("invalid failure")
        return self


def mark(stage, value=None):
    data = trace.get()
    if data is not None:
        data.setdefault(stage, value if value is not None else life.iso(datetime.utcnow()))


async def _attempt(db, uid, gid):
    return await db.scalar(select(ChatGroupAttempt).where(
        ChatGroupAttempt.user_id == uid, ChatGroupAttempt.generation_id == gid).with_for_update())


async def persist_server(sessions, uid, gid, stages):
    try:
        async with asyncio.timeout(2), sessions.begin() as db:
            await guard_business_write(db)
            attempt = await _attempt(db, uid, gid)
            if attempt:
                prior = attempt.timing or {}
                attempt.timing = {**prior, "server": {**stages, **prior.get("server", {})}}
    except Exception:
        logger.warning("chat_wait_server_unavailable")


def submit_server(sessions, uid, gid, stages):
    # 不持有生成锁或 SSE 连接等待观测写入。
    task = asyncio.create_task(persist_server(sessions, uid, gid, dict(stages)))
    _background.add(task)
    task.add_done_callback(_background.discard)


async def save_play(db, uid, event):
    row = (await db.execute(select(ChatVoiceMessage.conversation_id, ChatVoiceMessage.role, ConversationLog.round_id)
        .join(ConversationLog, ConversationLog.id == ChatVoiceMessage.conversation_id)
        .where(ChatVoiceMessage.user_id == uid, ConversationLog.user_id == uid,
               ChatVoiceMessage.audio_id == event.audio_id, ChatVoiceMessage.availability == "available",
               ChatVoiceMessage.cleanup_status == "none"))).one_or_none()
    if not row:
        return False
    if row.role == "assistant":
        gid = await db.scalar(select(ChatGeneration.generation_id).where(ChatGeneration.user_id == uid,
            ChatGeneration.round_id == row.round_id, ChatGeneration.state == "success"))
    else:
        gid = await db.scalar(select(ChatGroupAttempt.generation_id).where(ChatGroupAttempt.user_id == uid,
            ChatGroupAttempt.trigger_message_id == row.conversation_id, ChatGroupAttempt.operation == "send"))
    attempt = await _attempt(db, uid, gid) if gid else None
    if not attempt:
        return False
    prior = attempt.timing or {}
    plays = dict(prior.get("plays", {}))
    plays.setdefault(str(row.conversation_id), event.elapsed_ms)
    attempt.timing = {**prior, "plays": plays}
    return True


async def save_reply(db, uid, event, terminal):
    sub = await life.find_submission(db, uid, event.operation, event.request_id)
    if not sub or sub.record_state != "active" or sub.accepted_generation_id != event.generation_id:
        return False
    gid = sub.accepted_generation_id
    gen = await db.get(ChatGeneration, gid)
    if not gen or gen.user_id != uid:
        return False
    if event.outcome in ("success", "failed", "superseded") and gen.state != event.outcome:
        return False
    if event.outcome == "success":
        if gen.round_id != event.round_id:
            return False
        types = list(await db.scalars(select(ConversationLog.message_type).where(
            ConversationLog.user_id == uid, ConversationLog.round_id == gen.round_id,
            ConversationLog.role == "assistant").order_by(ConversationLog.sort_seq)))
        if (not types or event.voice is not None and "voice" not in types
                or "voice" in types and event.t7 is not None and event.voice is None
                or types[0] == "voice" and event.t6 != event.voice):
            return False
    attempt = await _attempt(db, uid, gid)
    if not attempt or attempt.operation != sub.operation or attempt.channel != "h5":
        return False
    if event.action and event.operation == "send":
        kind = await db.scalar(select(ConversationLog.message_type).where(ConversationLog.user_id == uid,
            ConversationLog.id == attempt.trigger_message_id))
        if (kind not in ("text", "voice") or event.action.source != "retry_send" and
                (event.action.source == "text") != (kind == "text")):
            return False
    data = dict(attempt.timing or {})
    device = dict(clock_id=event.clock_id, terminal=terminal, page=event.page)
    if event.action:
        action = {**device, **event.action.model_dump(mode="json", exclude_none=True)}
        if "action" in data and data["action"] != action:
            # 页面状态可能在受理和到达之间改变，首次动作的时间及来源不可变。
            if any(data["action"].get(key) != action.get(key) for key in ("clock_id", "first", "t0", "source")):
                return False
        saved = dict(data.setdefault("action", action))
        if "server_at_origin" not in saved and "server_at_origin" in action:
            saved.update(server_at_origin=action["server_at_origin"], uncertainty_ms=action["uncertainty_ms"])
            data["action"] = saved
    if event.outcome != "accepted":
        evidence = event.model_dump(include={"outcome", "t5", "t6", "voice", "t7", "failure"}, exclude_none=True)
        key = "unknown" if event.outcome == "unverified" else "result"
        data.setdefault(key, {**device, **evidence})
    attempt.timing = data
    return True


async def original_attempt(db, attempt):
    """按有效代真实受理顺序回找末条，不能用重试回复的受理时间替换原输入。"""
    if attempt.operation == "send":
        return attempt
    last = await db.scalar(select(ChatGenerationMessage.conversation_id).where(
        ChatGenerationMessage.user_id == attempt.user_id,
        ChatGenerationMessage.generation_id == attempt.generation_id)
        .order_by(ChatGenerationMessage.ordinal.desc()).limit(1))
    if last is None:
        return None
    return await db.scalar(select(ChatGroupAttempt).where(ChatGroupAttempt.user_id == attempt.user_id,
        ChatGroupAttempt.group_id == attempt.group_id, ChatGroupAttempt.trigger_message_id == last,
        ChatGroupAttempt.operation == "send"))


def durations(data, original=None, *, accepted_at=None):
    """只对同一单调时钟做差。T1 是服务端时间，仅在有校时点时给出带误差的估计。"""
    data = data or {}
    action = data.get("action", {})
    source = (original or {}).get("action", {}) if action.get("source") == "retry_reply" else action
    result = data.get("result", {})
    values = {}
    def interval(key, begin, end):
        if begin is not None and end is not None and end >= begin:
            values[key] = end - begin
    if source.get("source") != "retry_reply" and "t0" in source and source.get("page") != "clock_error":
        origin = source.get("server_at_origin")
        if accepted_at is not None and origin is not None:
            accepted = int((accepted_at - datetime(1970, 1, 1)).total_seconds()*1000) - origin
            interval("to_accepted_ms", source["t0"], accepted)
            interval("first_to_accepted_ms", source["first"], accepted)
            values["uncertainty_ms"] = source["uncertainty_ms"]
        values["paused_ms"] = sum(end-start for start, end in source.get("pauses", []))
    if not result or result.get("page") == "clock_error":
        return values
    interval("render_ms", result.get("t5"), result.get("t6"))
    interval("remaining_ms", result.get("t6"), result.get("t7"))
    if action.get("source") == "retry_reply" and action.get("clock_id") == result["clock_id"]:
        interval("retry_received_ms", action["t0"], result.get("t5"))
        interval("retry_ready_ms", action["t0"], result.get("t6"))
    if (source.get("clock_id") != result["clock_id"] or source.get("page") == "clock_error"
            or source.get("source") == "retry_reply"):
        return values
    for key, field in (("received", "t5"), ("ready", "t6"), ("complete", "t7"),
                       ("first_voice", "voice"), ("failure", "failure")):
        interval(key+"_ms", source.get("t0"), result.get(field))
    interval("original_ready_ms", source.get("first"), result.get("t6"))
    if source.get("pauses"):
        resumed = source["pauses"][-1][1]
        interval("resume_received_ms", resumed, result.get("t5"))
        interval("resume_ready_ms", resumed, result.get("t6"))
    return values


def snapshot(attempt, generation, original=None, original_generation=None):
    """提供不含内容的分段时间。末条输入和重试回复可能分别来自两个文档时钟。"""
    data = attempt.timing or {}
    if attempt.operation != "resend":
        original, original_generation = attempt, generation
    source = (original.timing or {}) if original else {}
    accepted = original_generation.accepted_at if original_generation else None
    values = durations(data, source, accepted_at=accepted)
    server = dict(data.get("server", {}))
    for key, instant in (("accepted", accepted), ("attempt_accepted", generation.accepted_at),
                         ("decision", generation.decision_at), ("commit_observed", generation.commit_observed_at),
                         ("terminal", generation.terminal_at)):
        if instant is not None:
            server[key] = life.iso(instant)
    stages = {"pack","context","prompt","main","processing"}
    stages.update(k[:-6] for k in server if k.startswith(("tts_","save_")) and k.endswith("_start"))
    for stage in stages:
        finish = stage+("_ready" if stage.startswith("save_") else "_end")
        if stage+"_start" in server and finish in server:
            gap = datetime.fromisoformat(server[finish]) - datetime.fromisoformat(server[stage+"_start"])
            if gap.total_seconds() >= 0:
                values[stage+"_ms"] = round(gap.total_seconds()*1000)
    starts = [v for k,v in server.items() if k.startswith("tts_") and k.endswith("_start")]
    ends = [v for k,v in server.items() if k.startswith(("tts_","save_")) and k.endswith(("_ready","_end"))]
    if starts and ends:
        span = datetime.fromisoformat(max(ends)) - datetime.fromisoformat(min(starts))
        if span.total_seconds()>=0:
            values["synthesis_span_ms"] = round(span.total_seconds()*1000)
    required = []
    if generation.state == "success":
        required.extend(("received_ms", "ready_ms", "complete_ms"))
        if any(m["type"]=="voice" for m in (attempt.delivery or {}).get("final", {}).get("items", [])):
            required.append("first_voice_ms")
    if generation.state == "failed":
        required.append("failure_ms")
    return dict(input_id=original.trigger_message_id if original else None,
                action=source.get("action"), retry_action=data.get("action") if attempt.operation=="resend" else None,
                server=server, result=data.get("result"), plays=data.get("plays", {}),
                unknown=data.get("unknown"), durations=values, missing=[k for k in required if k not in values])
