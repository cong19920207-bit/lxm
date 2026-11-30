"""只接收本账号可逐回合证明来源的互动，在内存中选择一个日常主题。"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta, timezone

from sqlalchemy import and_, case, literal, or_, select

from backend.models.chat_lifecycle import ChatGeneration as G
from backend.models.chat_lifecycle import ChatGenerationMessage as M
from backend.models.chat_lifecycle import ChatSubmission as S
from backend.models.chat_lifecycle import ChatSubmissionMessage as SM
from backend.models.conversation_log import ConversationLog as L
from backend.models.realtime_voice import VoiceCall, VoiceCallTurn, VoiceMemoryJob
from backend.services.chat_completed_history import _eligible, _turn


@dataclass(frozen=True)
class Eligibility:
    qualified: bool
    topic: str | None = field(default=None, repr=False)


TOPICS = {
    "旅行": ("旅行", "出游", "徒步", "旅途"),
    "阅读": ("读书", "阅读", "小说", "书店"),
    "音乐": ("音乐", "吉他", "钢琴", "听歌"),
    "美食": ("烘焙", "做菜", "做饭"),
    "运动": ("跑步", "羽毛球", "游泳"),
    "绘画": ("素描", "画画", "绘画"),
    "园艺": ("种花", "园艺"),
    "摄影": ("摄影", "拍照"),
    "手工": ("编织", "手工", "陶艺"),
}
PRIVATE = (
    "不想提",
    "保密",
    "私密",
    "秘密",
    "住院",
    "确诊",
    "病历",
    "欠债",
    "借款",
    "隐私",
    "住址",
    "手机号",
    "病情",
    "去世",
    "葬礼",
)


def topic_column(column):
    """数据库只投影受控的主题标签，正文不会成为选题服务的返回值。"""
    return case(
        (or_(*(column.contains(term) for term in PRIVATE)), None),
        *((or_(*(column.contains(word) for word in words)), topic) for topic, words in TOPICS.items()),
        else_=None,
    )


async def proven_text(db, uid, start, now):
    generations = await db.execute(
        select(G.generation_id, G.round_id, G.decision_at)
        .where(G.user_id == uid, G.state == "success", G.decision_at.between(start, now))
        .order_by(G.decision_at.desc(), G.generation_id)
    )
    result = []
    for gid, rid, occurred in generations:
        members = set(
            await db.scalars(
                select(M.conversation_id).where(
                    M.user_id == uid, M.generation_id == gid, M.in_prompt.is_(True)
                )
            )
        )
        if not members:
            continue
        links = (
            await db.execute(
                select(SM.conversation_id, S.channel, S.record_state, S.expires_at, S.accepted_generation_id)
                .join(S, and_(SM.submission_id == S.id, SM.user_id == S.user_id))
                .where(
                    SM.user_id == uid,
                    SM.conversation_id.in_(members),
                    or_(S.operation == "send", S.accepted_generation_id == gid),
                )
            )
        ).all()
        if (
            {l.conversation_id for l in links} != members
            or len({l.channel for l in links}) != 1
            or any(
                l.channel not in {"h5", "open"}
                or l.record_state != "active"
                or not l.accepted_generation_id
                or l.expires_at <= now
                for l in links
            )
        ):
            continue
        # 与项目完成回合的 role 顺序和送达过滤一致，不因取资格加载原文。
        rows = list(
            (
                await db.execute(
                    select(
                        L.id,
                        L.role,
                        L.delivery_status,
                        L.skipped_in_prompt,
                        L.created_at,
                        L.sort_seq,
                        literal("").label("content"),
                    )
                    .where(L.user_id == uid, L.round_id == rid, or_(L.role == "assistant", L.id.in_(members)))
                    .order_by(L.sort_seq, L.id)
                )
            ).all()
        )
        if (
            {r.id for r in rows if r.role == "user"} != members
            or any(not _eligible(r, ()) for r in rows)
            or not _turn(rid, "modern_success", rows)
        ):
            continue
        result.append((occurred, members))
    return result


async def eligible_text(db, uid, clock):
    now = clock().astimezone(timezone.utc).replace(tzinfo=None)
    return await proven_text(db, uid, now - timedelta(days=7), now)


async def text_topics(db, uid, events, now):
    ids = {i for _, members in events for i in members}
    if not ids:
        return []
    rows = await db.execute(
        select(topic_column(L.content).label("topic"), L.created_at)
        .where(
            L.user_id == uid,
            L.id.in_(ids),
            L.role == "user",
            L.skipped_in_prompt.is_(False),
            L.persona_risk_flag.is_(False),
            L.created_at.between(now - timedelta(days=7), now),
        )
        .order_by(L.created_at.desc())
    )
    return [(topic, at) for topic, at in rows if topic]


def pick(topics):
    if not topics:
        return None
    counts = Counter(topic for topic, _ in topics)
    newest = {topic: max(at for name, at in topics if name == topic) for topic in counts}
    return max(counts, key=lambda topic: (counts[topic], newest[topic], topic))


async def check_text(db, uid, clock):
    now = clock().astimezone(timezone.utc).replace(tzinfo=None)
    events = await proven_text(db, uid, now - timedelta(days=7), now)
    if not any(at >= now - timedelta(hours=48) for at, _ in events):
        return Eligibility(False)
    return Eligibility(True, pick(await text_topics(db, uid, events, now)))


async def proven_voice(db, uid, start, now):
    """同一已连接通话、同一问答。只投影发生时间及当前可读的日常主题。"""
    call, turn, job = VoiceCall, VoiceCallTurn, VoiceMemoryJob
    readable = and_(
        turn.effective_text_cleared_at.is_(None),
        turn.effective_text_expires_at > now,
        or_(call.transcript_expires_at.is_(None), call.transcript_expires_at > now),
    )
    audible = or_(
        turn.played_audio_ms > 0,
        turn.effective_text_evidence.in_(("full", "exact_played", "confirmed_sentences")),
    )
    # 既有任务仅在 eligible_turn 确认用户输入且回复已播出后才能入队。
    # skipped 既可能是空 ASR，也可能是短回应；没有成功入队证据时不能反推。
    admitted = (
        select(job.id)
        .where(
            job.call_id == turn.call_id,
            job.turn_id == turn.id,
            job.turn_index == turn.turn_index,
            or_(
                job.status.in_(("pending", "processing", "success", "failed")),
                job.attempt_count > 0,
                and_(job.status == "cancelled", job.fail_reason.in_(("source_expired", "retention_expired"))),
            ),
        )
        .exists()
    )
    speech = case(
        (readable, turn.user_text_final.regexp_match(r"\S")),
        else_=or_(turn.memory_status.in_(("processing", "success")), admitted),
    )
    rows = await db.execute(
        select(
            turn.finalized_at,
            case((readable, topic_column(turn.user_text_final)), else_=None),
        )
        .join_from(turn, call, call.call_id == turn.call_id)
        .where(
            call.user_id == uid,
            call.connected_at.is_not(None),
            call.cleared_run_id.is_(None),
            call.deleted_at.is_(None),
            call.deletion_fence_at.is_(None),
            turn.question_id != "",
            turn.reply_id != "",
            turn.turn_status.in_(("finalized", "interrupted")),
            turn.finalized_at.between(start, now),
            turn.user_content_safety_status == "passed",
            turn.assistant_content_safety_status == "passed",
            turn.user_crisis_status == "passed",
            turn.assistant_crisis_status == "passed",
            audible,
            speech,
        )
    )
    return rows.all()


async def check(db, uid, clock):
    now = clock().astimezone(timezone.utc).replace(tzinfo=None)
    start = now - timedelta(days=7)
    recent = now - timedelta(hours=48)
    text = await proven_text(db, uid, start, now)
    voice = await proven_voice(db, uid, start, now)
    if not any(at >= recent for events in (text, voice) for at, _ in events):
        return Eligibility(False)
    topics = await text_topics(db, uid, text, now)
    topics.extend((tag, at) for at, tag in voice if tag)
    return Eligibility(True, pick(topics))
