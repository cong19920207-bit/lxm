"""只供本次普通聊天使用的依据。正文、音频线索、配置对象均不进入追踪。"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import math
import re

from sqlalchemy import and_, func, select

from backend.models import ChatGroupAttempt, ChatVoiceMessage as Media, ConversationLog as Log, VoiceDraft
from backend.models.chat_lifecycle import ChatGeneration, ChatGenerationMessage as Member
from backend.services.chat_timing import TIMING
from backend.services.chat_voice_capabilities import Capabilities, ChatContext, decide, load_published
from backend.services.chat_voice_listening import ListeningState, read_listening
from backend.services.chat_voice_origin import MessageOrigin, group_origins


@dataclass(frozen=True)
class VoiceUsage:
    # 最近十轮（由近至远），每轮只保留实际交付的语音消息 ID。
    rounds: tuple[tuple[str, tuple[int, ...]], ...]
    distance: int | None
    last: tuple[str, tuple[int, ...]] | None = None
    known: bool = True

    def render(self):
        if not self.known:
            return "【语音消息信息】\n最近一次语音回复：未知\n近期语音回复次数：未知"
        last = f"{self.distance} 轮之前" if self.distance else "尚未发送过"
        count = sum(bool(ids) for _, ids in self.rounds)
        return (f"【语音消息信息】\n最近一次语音回复：{last}"
                f"\n最近 {len(self.rounds)} 轮语音回复次数：{count} 次")


async def usage(db, uid, history):
    """复用按本人、成功状态、角色、入包成员核实过的完整轮，不能按气泡或模型选择计数。"""
    recent = history.rounds[::-1]
    mids = [m.id for turn in recent for m in turn.messages if m.role == "assistant"]
    found = {}
    if mids:
        query = (select(Log.id, Log.message_type, Media.conversation_id)
                 .outerjoin(Media, and_(Media.conversation_id == Log.id, Media.user_id == uid,
                                       Media.role == "assistant"))
                 .where(Log.user_id == uid, Log.role == "assistant", Log.id.in_(mids)))
        for mid, kind, proof in await db.execute(query):
            if (kind == "voice") != (proof is not None):
                return VoiceUsage((), None, known=False)
            found[mid] = proof is not None
        if set(mids) != found.keys():
            return VoiceUsage((), None, known=False)
    rounds = tuple((r.key, tuple(m.id for m in r.messages if found.get(m.id))) for r in recent)
    for position, item in enumerate(rounds, 1):
        if item[1]:
            return VoiceUsage(rounds[:10], position, item)
    # 语音上线后的正式轮都有 round_id。历史展示窗口外只查最后一条语音与其后的轮数。
    if recent:
        before = recent[-1].messages[0].sort_seq
        ordinary = (select(Log.round_id, Log.id, Log.sort_seq, Log.message_type)
                    .where(Log.user_id == uid, Log.role == "assistant", Log.round_id.is_not(None),
                           Log.sort_seq < before, Log.skipped_in_prompt.is_(False),
                           (Log.delivery_status.is_(None) | (Log.delivery_status == "delivered")),
                           select(ChatGeneration.generation_id).where(
                               ChatGeneration.round_id == Log.round_id, ChatGeneration.user_id == uid,
                               ChatGeneration.state != "success").exists().is_(False)))
        # 需要对应的成功用户消息，排除主动消息和没有正式对话的记录。
        source = Log.__table__.alias("turn_user")
        ordinary = ordinary.where(select(source.c.id).where(
            source.c.user_id == uid, source.c.round_id == Log.round_id,
            source.c.role == "user", source.c.delivery_status == "delivered",
            source.c.skipped_in_prompt.is_(False)).exists()).subquery()
        old = (select(ordinary.c.round_id, ordinary.c.sort_seq, Media.conversation_id)
               .outerjoin(Media, and_(Media.conversation_id == ordinary.c.id, Media.user_id == uid,
                                     Media.role == "assistant")).where(ordinary.c.message_type == "voice"))
        latest = (await db.execute(old.order_by(ordinary.c.sort_seq.desc()).limit(1))).first()
        if latest:
            voices = tuple(row.conversation_id for row in await db.execute(
                old.where(ordinary.c.round_id == latest.round_id).order_by(ordinary.c.sort_seq)))
            if None in voices:
                return VoiceUsage((), None, known=False)
            later = await db.scalar(select(func.count(func.distinct(ordinary.c.round_id))).where(
                ordinary.c.sort_seq > latest.sort_seq, ordinary.c.round_id != latest.round_id))
            return VoiceUsage(rounds[:10], len(rounds) + later + 1, (latest.round_id, voices))
    return VoiceUsage(rounds[:10], None)


_SELF_REPORT = re.compile(
    r"(?:^|[，,。！!？?；;\n])(?:但|但是|其实|可是|现在|后来)?我(?:现在|此刻|这会儿)?"
    r"(?:真的|确实|其实|还是)?(?P<negative>一点也不|一点都不|并不|并没有|没有|不)?"
    r"(?:好|很|挺|特别|非常|太|有点)?(?P<feeling>难过|伤心|悲伤|开心|高兴|生气|惊讶|平静)"
    r"(?:啦|呀|啊|了|的)?[。！!…~～]*$"
)
_FEELINGS = {"难过":"sad","伤心":"sad","悲伤":"sad","高兴":"happy","开心":"happy",
             "生气":"angry","惊讶":"surprise","平静":"neutral"}


def _contradicts_words(transcript, emotion):
    """只用本人明确表达的末句排除矛盾，不补标签、猜潜台词或对分句投票。"""
    report = _SELF_REPORT.search(re.sub(r"\s+", "", transcript))
    if not report or not isinstance(emotion,str):
        return False
    stated = _FEELINGS[report["feeling"]]
    if report["negative"]:
        return emotion == stated
    return (stated, emotion) in (("sad", "happy"), ("happy", "sad"))


def render_cues(values, duration, *, transcript=""):
    labels = {"happy":"开心", "angry":"生气", "neutral":"平静", "sad":"悲伤", "surprise":"惊讶"}
    lines, end = [], 0
    for item in values if isinstance(values, list) else ():
        if not isinstance(item, dict):
            return ()
        start, stop = item.get("start_ms"), item.get("end_ms")
        if type(start) is not int or type(stop) is not int or not end <= start < stop <= duration:
            return ()
        end = stop
        emotion = item.get("emotion")
        fields = [labels[emotion]] if isinstance(emotion, str) and emotion in labels else []
        for key, name in (("speech_rate", "语速"), ("volume", "音量")):
            value = item.get(key)
            if type(value) in (int, float) and -1e308 < value < 1e308 and math.isfinite(value):
                fields.append(f"{name} {value}")
        if fields:
            lines.append(f"{start}–{stop}ms " + "、".join(fields))
    # 临时稿只保存时段，不能可靠地逐字对齐。末句冲突时舍弃该条附加信息，原话完整保留。
    if lines and _contradicts_words(transcript, values[-1].get("emotion")):
        return ()
    return tuple(lines) if any(not line.endswith("ms 平静") for line in lines) else ()


@dataclass(frozen=True)
class TurnInput:
    id: int
    body: str = field(repr=False)
    message_type: str
    origin: MessageOrigin | None
    cues: tuple[str, ...] = field(default=(), repr=False)


_REASONS = {
    "unsupported_channel":"当前渠道仅支持文字", "reply_closed":"当前未开放语音回复",
    "playback_unavailable":"当前设备无法播放", "insufficient_time":"剩余时间不足",
    "voice_unverified":"暂无可用音色", "output_unverified":"当前终端尚未验证",
    "tts_unverified":"语音合成服务暂不可用",
}


@dataclass(frozen=True)
class TurnVoice:
    group_id: str
    operation: str
    channel: str
    terminal: str
    inputs: tuple[TurnInput, ...]
    inherited: dict | None
    usage: VoiceUsage
    listening: ListeningState
    capability: Capabilities
    templates: dict = field(default_factory=dict, repr=False)
    context_meta: dict = field(default_factory=dict, repr=False)

    @property
    def fact_check_enabled(self):
        return self.templates.get("fact_check_enabled") is True

    @property
    def voice_consistency_enabled(self):
        return self.templates.get("voice_consistency_enabled") is True

    def constraints(self):
        parts = []
        if self.listening.restricted:
            parts.append("用户目前不便收听。没有本人明确改口时只用文字。")
        reason = self.capability.reply_reason
        if reason:
            parts.append(_REASONS.get(reason, "当前无法提供语音") + "，本轮只能输出文字。")
        return "\n".join(["【本轮约束】", *parts]) if parts else ""

    def cue_block(self):
        parts = [f"消息 {m.id}：" + "；".join(m.cues) for m in self.inputs if m.cues]
        if not parts:
            return ""
        return "\n".join(["【分句线索】仅为推测，优先原话和上下文。勿凭语速音量推断情绪、处境或意愿。", *parts])

    def references(self):
        return "姓名、日期或关键否定不清时先澄清，口述和文字更正同等有效。本轮各条按顺序的消息 ID 和原文长度（码点）：" + "、".join(
            f"{m.id}（{len(m.body)}）" for m in self.inputs)


@dataclass(frozen=True)
class VoicePlan:
    turn: TurnVoice = field(repr=False)
    history: tuple = field(repr=False)
    dropped: tuple[str, ...] = ()
    budget_closed: bool = False

    def audit(self):
        turn = self.turn
        return {**turn.context_meta, "terminal": turn.terminal, "config_version": turn.capability.config_version,
                "fact_check_enabled":turn.fact_check_enabled,
                "voice_consistency_enabled":turn.voice_consistency_enabled,
                "input_types": [m.message_type for m in turn.inputs],
                "frequency": {"known": turn.usage.known, "distance": turn.usage.distance,
                              "rounds": turn.usage.rounds, "last": turn.usage.last},
                "ranges":[[str(m.id), 0, len(m.body)] for m in self.turn.inputs],
                "dropped":list(self.dropped), "budget_closed":self.budget_closed,
                "reply_reason":self.turn.capability.reply_reason, "restricted":self.turn.listening.restricted}


async def load_turn(sessions, handle, raw):
    from backend.services.chat_voice_admin import environment, verification
    from backend.services.chat_lifecycle import LostOwnership
    uid, gid = handle.user_id, handle.generation_id
    pub = await load_published(environment(), sessions)
    async with sessions() as db:
        attempt = await db.get(ChatGroupAttempt, gid)
        if not attempt or attempt.user_id != uid:
            raise LostOwnership()
        origins = await group_origins(db, uid, gid)
        members = (select(Log, Member.ordinal, VoiceDraft.cues, Media.duration_ms)
                   .join(Member, Member.conversation_id == Log.id)
                   .outerjoin(VoiceDraft, and_(VoiceDraft.user_id == uid, VoiceDraft.bound_message_id == Log.id,
                                              VoiceDraft.state == "bound"))
                   .outerjoin(Media, and_(Media.user_id == uid, Media.conversation_id == Log.id,
                                          Media.role == "user", Media.availability == "available"))
                   .where(Log.user_id == uid, Log.role == "user", Member.generation_id == gid,
                          Member.user_id == uid, Member.in_prompt.is_(True)).order_by(Member.ordinal))
        actual = (await db.execute(members)).all()
        expected = [(mid, ordinal) for mid, ordinal, included in raw.current_refs if included]
        if (not actual or [(row.id, n) for row, n, *_ in actual] != expected
                or tuple(row.content for row, *_ in actual) != raw.current_messages):
            raise LostOwnership()
        inputs = []
        for row, _, values, duration in actual:
            origin = origins.get(row.id)
            allowed = origin and origin.reason == "verified" and row.message_type == "voice" and duration
            inputs.append(TurnInput(row.id, row.content, row.message_type, origin,
                                    render_cues(values, duration, transcript=row.content) if allowed else ()))
        playback = attempt.playback or {}
        terminal = playback.get("terminal", "")
        time_left = handle.deadline_at - datetime.utcnow() > timedelta(milliseconds=TIMING.commit_reserve_ms)
        ctx = ChatContext(uid, terminal, attempt.channel == "h5", False,
                          playback.get("can_play") is True, False, False, time_left)
        capability = decide(pub, ctx, await verification(db, pub, terminal))
        config = getattr(raw, "config", None)
        meta = dict(environment=environment(), model_id=getattr(config, "reply_model", None),
                    prompt_version=getattr(getattr(config, "reply_settings", None), "version", None),
                    level=getattr(raw, "round_context", {}).get("level"))
        return TurnVoice(attempt.group_id, attempt.operation, attempt.channel, terminal, tuple(inputs),
                         attempt.requirement, await usage(db, uid, raw.history_candidates),
                         await read_listening(db, uid), capability, context_meta=meta)
