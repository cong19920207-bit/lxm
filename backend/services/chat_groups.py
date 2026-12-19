"""只以当前有效代判断重试。旧失败不会因一次拒绝而被替换或重新开放。"""
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select

from backend.models import ChatGroupAttempt
from backend.models.chat_lifecycle import (ChatResendQuota, ChatUserState, ChatGeneration,
                                           ChatGenerationMessage, ChatSubmission)
from backend.services import chat_lifecycle as life
from backend.services.chat_service import generation_inputs, fetch_open_window_user_rows, pending_inputs


async def handover(db, user_state, old, now):
    """在账号锁内确认可打断的尝试，以及新一代须承接的完整有序输入。"""
    uid = user_state.user_id
    prior = await attempt_for(db, uid, old, current=True)
    if not old or old.state in ("success", "failed"):
        return prior, []
    if (old.state == "pending" and old.phase in ("admitted","running")
            and not old.commit_marker and old.deadline_at <= now):
        # 与 reconcile 共用锁和超时判据。提交准备或结果未明的旧轮仍不能被打断。
        await life._terminal(db,user_state,old,"failed","deadline_exceeded",now)
        return prior, []
    if (not prior or prior.closed_by_generation_id or old.phase not in ("admitted", "running")
            or life.projection(old, now)["processing_state"] != "pending"):
        raise life.AdmissionError(10110)
    rows = await pending_inputs(db, uid, old, current=True)
    ids = await db.scalars(select(ChatGenerationMessage.conversation_id).where(
        ChatGenerationMessage.user_id == uid, ChatGenerationMessage.generation_id == old.generation_id
    ).order_by(ChatGenerationMessage.ordinal).with_for_update())
    if (not rows or rows[0].sort_seq != prior.anchor_sort_seq or list(ids) != [r.id for r in rows]):
        raise life.AdmissionError(10110)
    return prior, rows


async def effective_trigger(db, uid, generation_id):
    """供 T0 关联使用。仅指向有效代的最后一次动作，时间仍由客户端采集。"""
    entry = (await db.execute(select(ChatGroupAttempt, ChatSubmission.request_id)
        .join(ChatUserState, ChatUserState.current_generation_id == ChatGroupAttempt.generation_id)
        .join(ChatSubmission, ChatSubmission.accepted_generation_id == ChatGroupAttempt.generation_id)
        .where(ChatUserState.user_id == uid, ChatGroupAttempt.user_id == uid, ChatSubmission.user_id == uid,
               ChatGroupAttempt.generation_id == generation_id, ChatSubmission.record_state == "active",
               ChatSubmission.operation == ChatGroupAttempt.operation))).one_or_none()
    if not entry:
        return None
    attempt, key = entry
    return dict(group_id=attempt.group_id, generation_id=generation_id, operation=attempt.operation,
                request_id=key.decode(), message_id=attempt.trigger_message_id)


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
    from backend.services.chat_voice_terminal import terminal
    if not terminal(gen,attempt)["retryable"]:
        return None
    rows = await generation_inputs(db, uid, gen.generation_id, current=current)
    if (not rows or len(rows)>5 or rows[0].sort_seq != attempt.anchor_sort_seq
            or any(not row.content.strip() or row.delivery_status not in ("failed_timeout","failed_error")
                   for row in rows)):
        return None
    if channel == "open":
        # 原组仍须有可核验的受理顺序。去重记录的查询期限与当代组证据分开。
        if (attempt.operation=="legacy" or not gen.accepted_at
                or gen.accepted_at+timedelta(seconds=life.TIMING.retention_seconds)<=now):
            return None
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


def record_attempt(db, gen, prior, rows, operation, channel, *, join, origin, playback=None):
    if join and not prior:
        raise life.AdmissionError(10110)
    if prior and not join:
        prior.closed_by_generation_id = gen.generation_id
    db.add(ChatGroupAttempt(
        generation_id=gen.generation_id, user_id=gen.user_id,
        group_id=prior.group_id if join else gen.generation_id,
        anchor_sort_seq=prior.anchor_sort_seq if join else rows[0].sort_seq,
        operation=operation, channel=channel, origin=origin, playback=playback,
        previous_generation_id=prior.generation_id if join else None,
        trigger_message_id=rows[-1].id if operation=="send" else None,
        requirement=prior.requirement if join else None,
    ))
