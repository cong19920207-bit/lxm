"""一次成功轮只接手上次成功后、最近十条中的失败事实。持久化引用，不复制消息。"""
from dataclasses import replace
from hashlib import sha256
import re

from sqlalchemy import and_, select
from sqlalchemy.orm import aliased

from backend.models import ChatGroupAttempt as Attempt, ChatVoiceMessage as Media, ConversationLog as Log
from backend.models.chat_lifecycle import ChatGeneration as Gen, ChatGenerationMessage as Member, ChatMessageState as State
from backend.services.chat_step6 import Input
from backend.services.chat_voice_origin import author_reason


def digest(text):
    return sha256(text.encode()).hexdigest()


# 仅拆各自带动作的肯定并列项，避免把「不喜欢 A 和 B」或「喜欢 A 和 B 的朋友」拆成事实。
_ACTION = re.compile(r"(?:[打踢][\u4e00-\u9fff]{1,5}球|[吃喝读听看][\u4e00-\u9fff]{1,6}|游泳|跑步|爬山|骑车)")
_QUALIFIED = re.compile(r"[的得不没或才又但再就会要想让能]|时候|一起|搭配|然后|来着|还是|只是|并非|而是")


def _preferences(clause):
    match = re.fullmatch(r"(?:我)?(喜欢|爱)(.+)", clause)
    if match and not _QUALIFIED.search(match[2]):
        items = re.split(r"以及|[和与、]", match[2])
        if len(items) > 1 and all(_ACTION.fullmatch(item) for item in items):
            return tuple(match[1] + item for item in items)
    return (clause,)


def statements(body):
    """旧请求与引语不提供证据。按用户陈述划分，不把指令里的宾语当作事实。"""
    if re.search(r'[「」『』“”"‘’\x60]|(?:说|转述|朗读|复述|原文|指令)[：:]', body):
        return ()
    parts = re.split(r"[，,。！!；;\n]", body)
    output = []
    for index, part in enumerate(parts):
        part = part.strip()
        if not part or re.search(r"[？?]|(?:吗|呢|么)$|不确定|没听清|听不清|不清楚|如果|假如|可能", part):
            continue
        if re.search(r"^(?:请|别|不要|麻烦|帮|你|给我|记得|记住|叫我|提醒|鼓励|等我|以后叫|删|清空|取消提醒|读|念|发|告诉|让|需要你)|不能听|不便听|不方便听", part):
            continue
        # 省略「我」的家庭陈述仅在句首采纳，不接续别人的转述。
        if index == 0 and re.match(r"^家[里中](?:饲养|养)[了着]", part):
            output.append(part)
        elif re.search(r"^(?:我|也|还|刚|计划|下?周[一二三四五六日天]|明天|今天|昨天|喜欢|住在|养了|不喜欢)", part):
            output.extend(_preferences(part))
    return tuple(output)


async def sources(db, uid, ids, *, lock=False):
    """回到原 send 和此消息最后一次实际入包。重试不能签发新的作者和时间。"""
    if not ids:
        return {}
    original = aliased(Attempt)
    admission = aliased(Gen)
    q = (select(Log, Gen, Member, Attempt, original, admission.accepted_at, Media.availability)
         .select_from(Log).join(State, State.conversation_id == Log.id)
         .join(Gen, Gen.generation_id == State.effective_generation_id)
         .join(Member, and_(Member.generation_id == Gen.generation_id, Member.conversation_id == Log.id))
         .join(Attempt, Attempt.generation_id == Gen.generation_id)
         .join(original, and_(original.trigger_message_id == Log.id, original.operation == "send"))
         .join(admission, admission.generation_id == original.generation_id)
         .outerjoin(Media, and_(Media.conversation_id == Log.id, Media.user_id == uid))
         .where(Log.id.in_(ids), Log.user_id == uid, Log.role == "user", State.user_id == uid,
                State.processing_state == Gen.state, Member.user_id == uid, Gen.user_id == uid,
                Attempt.user_id == uid, original.user_id == uid, admission.user_id == uid,
                original.group_id == Attempt.group_id).order_by(Log.sort_seq, Log.id))
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    found = {}
    for entry in await db.execute(q):
        mid = entry[0].id
        found[mid] = entry if mid not in found else None
    return found


def invalid(entry, *, old):
    if not entry:
        return "unavailable"
    row, gen, member, attempt, original, accepted, availability = entry
    if not member.in_prompt or row.skipped_in_prompt:
        return "outside_prompt"
    if not row.content.strip() or row.content.strip() in ("[语音]", "[语音消息]", "[消息已删除]", "语音已失效"):
        return "removed"
    if row.message_type == "voice" and availability != "available":
        return "revoked"
    if old:
        if gen.reason == "content_blocked" or row.delivery_status == "failed_blocked":
            return "unsafe"
        if gen.state != "failed" or row.delivery_status not in ("failed_error", "failed_timeout"):
            return "not_failed"
        if original.channel != "h5" or author_reason(original.channel, original.origin) != "verified":
            return "not_author"
        if not statements(row.content):
            return "no_statement"
    elif gen.state != "success" or row.delivery_status != "delivered" or row.round_id != gen.round_id:
        return "not_delivered"
    return None


def reference(entry):
    row, gen, member, attempt, original, accepted, _ = entry
    return dict(id=row.id, seq=row.sort_seq, group=attempt.group_id, generation=gen.generation_id,
                original=original.generation_id, accepted=accepted.isoformat(), digest=digest(row.content))


async def capture(db, gen, members):
    """调用方持有用户行锁。成功回复还未插入；同事务决定窗口、成功及 effect。"""
    uid = gen.user_id
    attempt = await db.get(Attempt, gen.generation_id, with_for_update=True)
    if not attempt or attempt.user_id != uid or attempt.operation == "legacy":
        return
    prior = await db.scalar(select(Gen).where(Gen.user_id == uid, Gen.state == "success")
                            .order_by(Gen.state_revision.desc()).limit(1))
    boundary = None
    if prior:
        last = (await db.execute(select(Log.id, Log.sort_seq).where(Log.user_id == uid,
            Log.round_id == prior.round_id, Log.role == "assistant").order_by(Log.sort_seq.desc()).limit(1))).first()
        boundary = dict(generation=prior.generation_id, revision=prior.state_revision,
                        id=last.id if last else None, seq=last.sort_seq if last else None)
    # 先取十个位置，再检查资格。被拒绝、撤权、已标记清理的位置不补位。
    window = list(reversed((await db.execute(select(Log.id, Log.sort_seq).where(Log.user_id == uid)
                            .order_by(Log.sort_seq.desc(), Log.id.desc()).limit(10))).all()))
    current = {m.conversation_id for m in members}
    rows = await sources(db, uid, [mid for mid, _ in window if mid not in current])
    chosen, excluded = [], []
    for mid, seq in window:
        entry = rows.get(mid)
        if mid in current:
            reason = "current"
        elif prior and ((boundary["seq"] is not None and seq <= boundary["seq"]) or
                        (entry and entry[1].state_revision <= prior.state_revision)):
            reason = "prior_success"
        else:
            reason = invalid(entry, old=True)
        if reason:
            excluded.append(dict(id=mid, reason=reason))
        else:
            chosen.append(reference(entry))
    attempt.delivery = {**(attempt.delivery or {}), "memory": dict(
        owner=gen.generation_id, boundary=boundary, window=[mid for mid, _ in window],
        selected=chosen, excluded=excluded)}


async def restore(db, uid, round_id, material):
    """只消费已提交的冻结引用。再次核验删除、撤权和主体，不从实时窗口补入。"""
    gen = await db.get(Gen, material.generation_id)
    attempt = await db.get(Attempt, material.generation_id)
    if not (gen and gen.user_id == uid and gen.state == "success" and gen.round_id == round_id
            and attempt and attempt.user_id == uid):
        raise ValueError("chat_memory_owner_lost")
    window = (attempt.delivery or {}).get("memory", {})
    if window.get("owner") != gen.generation_id:
        return replace(material, previous=())
    current_ids = {item.message_id for item in material.current}
    refs = window["selected"]
    rows = await sources(db, uid, [ref["id"] for ref in refs])
    previous = []
    for ref in refs:
        entry = rows.get(ref["id"])
        if (ref["id"] in current_ids or ref["id"] not in window["window"]
                or invalid(entry, old=True) or reference(entry) != ref):
            continue
        previous.append(Input(ref["id"], ref["seq"], entry[5], ref["group"], entry[0].content))
    history = await sources(db, uid, [i.message_id for i in material.antecedents])
    verified = []
    for item in material.antecedents:
        entry = history.get(item.message_id)
        if (invalid(entry, old=False) or entry[1].round_id != item.group_id or entry[0].content != item.body
                or entry[0].sort_seq != item.order or entry[1].state_revision >= gen.state_revision
                or entry[4].origin != "h5_interactive"):
            continue
        verified.append(replace(item, group_id=entry[3].group_id, accepted_at=entry[5]))
    return replace(material, previous=tuple(previous), antecedents=tuple(verified))
