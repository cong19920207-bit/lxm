"""只以当前有效代判断重试。旧失败不会因一次拒绝而被替换或重新开放。"""
from dataclasses import dataclass
from datetime import timedelta

from backend.models import ChatGroupAttempt
from backend.models.chat_lifecycle import ChatResendQuota, ChatUserState, ChatGeneration
from backend.services import chat_lifecycle as life
from backend.services.chat_service import generation_inputs, fetch_open_window_user_rows


@dataclass(frozen=True)
class Candidate:
    attempt: ChatGroupAttempt
    version: str
    rows: list
    quota: ChatResendQuota | None
    limited: bool

    @property
    def target(self):
        return self.attempt.group_id, self.version

    def fields(self):
        return dict(group_id=self.attempt.group_id, group_version=self.version)


async def attempt_for(db, uid, gen, *, current=False):
    if not gen or gen.user_id != uid:
        return None
    record = await db.get(ChatGroupAttempt, gen.generation_id, with_for_update=current, populate_existing=current)
    return record if record and record.user_id == uid else None


async def candidate(db, uid, now, *, channel="h5", current=False, gen=None):
    if not current:
        us = await db.get(ChatUserState, uid)
        gen = await db.get(ChatGeneration, us.current_generation_id) if us and us.current_generation_id else None
    if not gen or gen.user_id != uid or gen.state != "failed" or gen.reason == "content_blocked":
        return None
    attempt = await attempt_for(db, uid, gen, current=current)
    if not attempt or attempt.closed_by_generation_id:
        return None
    rows = await generation_inputs(db, uid, gen.generation_id, current=current)
    if (not rows or len(rows)>5 or rows[0].sort_seq != attempt.anchor_sort_seq
            or any(row.delivery_status not in ("failed_timeout","failed_error") for row in rows)):
        return None
    if channel == "open":
        # v1 没有用户点击的组标识。同一未闭环窗口出现不同失败组时无法排除迟到的旧点击。
        window = await fetch_open_window_user_rows(db, uid, current=current)
        if ({row.id for row in window} != {row.id for row in rows}
                or (attempt.requirement or {}).get("voice_request") == "voice_only"):
            return None
    quota = await db.get(ChatResendQuota,(uid,attempt.anchor_sort_seq),
                         with_for_update=current,populate_existing=current)
    limited = bool(quota and quota.expires_at > now and quota.accepted_count >= 2)
    return Candidate(attempt, str(gen.state_revision), rows, quota, limited)


def charge(db, choice, target, now):
    if not choice or (target is not None and target != choice.target):
        raise life.AdmissionError(10107)
    if choice.limited:
        raise life.AdmissionError(10105)
    quota = choice.quota
    if not quota:
        quota = ChatResendQuota(user_id=choice.attempt.user_id, batch_sort_seq=choice.attempt.anchor_sort_seq)
        db.add(quota)
    if not quota.expires_at or quota.expires_at <= now:
        quota.window_started_at = now
        quota.expires_at = now + timedelta(seconds=60)
        quota.accepted_count = 0
    quota.accepted_count += 1


def record_attempt(db, gen, prior, rows, operation, channel, *, join):
    if join and not prior:
        raise life.AdmissionError(10110)
    if prior and not join:
        prior.closed_by_generation_id = gen.generation_id
    db.add(ChatGroupAttempt(
        generation_id=gen.generation_id, user_id=gen.user_id,
        group_id=prior.group_id if join else gen.generation_id,
        anchor_sort_seq=prior.anchor_sort_seq if join else rows[0].sort_seq,
        operation=operation, channel=channel,
        previous_generation_id=prior.generation_id if join else None,
        trigger_message_id=rows[-1].id if operation=="send" else None,
        requirement=prior.requirement if join else None,
    ))
