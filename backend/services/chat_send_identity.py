"""H5 首发核实和用户原声转正。录音、排队和建草稿不启动核实窗口。"""
import asyncio
from backend.services import chat_voice_usage as meter
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select

from backend.models import ChatSendIntent, ChatVoiceMessage
from backend.services import chat_lifecycle as life
from backend.services import chat_voice_drafts as drafts
from backend.services.chat_client_timing import CLIENT_TIMING
from backend.services.chat_voice_storage import StoredAudio, VoiceStorage
from backend.services.chat_timing import TIMING


@dataclass(frozen=True)
class VerifiedRecording:
    draft_id: str
    transcript: str
    media: StoredAudio
    samples: int
    environment: str


async def find(db, uid, key, *, current=False):
    query = select(ChatSendIntent).where(ChatSendIntent.user_id == uid,
                                         ChatSendIntent.request_id == key.encode())
    if current:
        query = query.with_for_update().execution_options(populate_existing=True)
    return await db.scalar(query)


def voice_fingerprint(draft_id, digest):
    return life.fingerprint({"operation": "send", "voice_draft_id": draft_id, "sha256": digest})


def check_duplicate(intent, sub, draft_id, content):
    if intent and intent.abandoned_at:
        raise life.AdmissionError(10110)
    if intent and intent.draft_id != draft_id:
        raise life.AdmissionError(10109)
    if not sub:
        if intent and intent.accepted_generation_id:
            # 常规去重记录已被清理。不能重新创建该次首发。
            raise life.AdmissionError(10110)
        return
    if sub.record_state != "active":
        raise life.AdmissionError(10110)
    if sub.fingerprint_version == 1:
        if draft_id or life.send_fingerprint(content) != sub.fingerprint:
            raise life.AdmissionError(10109)
    elif sub.fingerprint_version == 2:
        if not draft_id:
            raise life.AdmissionError(10109)
        if (not intent or not intent.audio_digest or intent.accepted_generation_id != sub.accepted_generation_id
                or voice_fingerprint(draft_id, intent.audio_digest) != sub.fingerprint):
            raise life.AdmissionError(10110)
    else:
        raise life.AdmissionError(10110)


async def ready(db, uid, key, draft_id, *, current=False):
    try:
        row = await drafts.owned(db, uid, draft_id, lock=current)
    except drafts.DraftError:
        raise life.AdmissionError(10110) from None
    if row.request_id != key.encode() or row.bound_message_id is not None:
        raise life.AdmissionError(10109)
    if (row.state != "ready" or row.expires_at <= await life.db_now(db)
            or row.environment != drafts.environment() or not row.audio_id or not row.object_key
            or not row.sha256 or not row.byte_size or not drafts.RATE <= row.samples <= drafts.LIMIT
            or not (row.transcript or "").strip() or len(row.transcript) > 2000):
        raise life.AdmissionError(10110)
    return row


def snapshot(row):
    return VerifiedRecording(row.draft_id, row.transcript, drafts.media(row), row.samples, row.environment)


async def verify(db, uid, key, draft_id):
    recording = snapshot(await ready(db, uid, key, draft_id))
    await db.commit()  # 不占用受理锁等待存储
    try:
        storage = VoiceStorage.configured(recording.environment)
        await meter.storage_io(db, storage, "_check", recording.media, recording.media)
    except Exception:
        raise life.AdmissionError(10110) from None
    return recording


async def prepare(db, uid, key, draft_id):
    if not key.strip():
        raise life.AdmissionError(10109)
    try:
        await life.lock_user(db, uid)
        intent = await find(db, uid, key, current=True)
        sub = await life.find_submission(db, uid, "send", key, current=True)
        if intent and intent.draft_id != draft_id:
            raise life.AdmissionError(10109)
        if sub or (intent and (intent.accepted_generation_id or intent.abandoned_at)):
            raise life.AdmissionError(10110)
        if not intent:
            if draft_id:
                await ready(db, uid, key, draft_id, current=True)
            now = await life.db_now(db)
            window = timedelta(milliseconds=CLIENT_TIMING["text_admission_reconcile_window_ms"])
            intent = ChatSendIntent(user_id=uid, request_id=key.encode(), draft_id=draft_id, prepared_at=now,
                                    window_until=now + window, expires_at=now + timedelta(seconds=TIMING.retention_seconds))
            db.add(intent)
        if intent.expires_at <= await life.db_now(db):
            raise life.AdmissionError(10110)
        result = dict(operation="send", request_id=key, prepared_at=life.iso(intent.prepared_at),
                      window_until=life.iso(intent.window_until), expires_at=life.iso(intent.expires_at))
        await db.commit()
        return result
    except BaseException:
        await db.rollback()
        raise


async def lock_input(db, uid, key, channel, recording, content):
    intent = await find(db, uid, key, current=True)
    if intent and (channel != "h5" or intent.expires_at <= await life.db_now(db)):
        raise life.AdmissionError(10110)
    if not recording:
        return intent, None
    if channel != "h5":
        raise life.AdmissionError(10109)
    row = await ready(db, uid, key, recording.draft_id, current=True)
    if snapshot(row) != recording or content != row.transcript.strip():
        raise life.AdmissionError(10110)
    if not intent:
        intent = ChatSendIntent(user_id=uid, request_id=key.encode(), draft_id=recording.draft_id,
                                expires_at=await life.db_now(db) + timedelta(seconds=TIMING.retention_seconds))
        db.add(intent)
    return intent, row


def bind(db, intent, draft, message, generation_id, now):
    if not intent:
        return
    intent.accepted_generation_id = generation_id
    intent.conversation_id = message.id
    if draft:
        intent.audio_digest = draft.sha256
        db.add(ChatVoiceMessage(audio_id=draft.audio_id, user_id=message.user_id, role="user",
                                conversation_id=message.id, object_key=draft.object_key,
                                byte_size=draft.byte_size, duration_ms=(draft.samples + 15) // 16,
                                sha256=draft.sha256, source="asr", created_at=now))
        draft.bound_message_id = message.id
        draft.state = "bound"
        draft.transcript = draft.ticket_hash = draft.pcm_hash = None
        drafts.clear_media(draft)


async def abandon(db, uid, key, *, apply, sessions):
    """只在 POST 时仲裁。提交应答不明时，客户端可以安全地再读同一结果。"""
    unknown = {"abandon_state": "unverified"}
    if not key.strip():
        return unknown
    cleanup_id = None
    try:
        async with asyncio.timeout(TIMING.probe_timeout_ms / 1000):
            if apply:
                await life.lock_user(db, uid)
            intent = await find(db, uid, key, current=apply)
            async def observed(result):
                # 走到本次仲裁终点才提交观测。持锁期间不允许发送抢占放弃结果。
                if apply and intent and not intent.abandon_requested_at:
                    intent.abandon_requested_at = await life.db_now(db)
                    await db.commit()
                return result
            if intent and intent.abandoned_at:
                return await observed({"abandon_state":"abandoned"})
            if intent and intent.accepted_generation_id:
                return await observed({"abandon_state":"accepted", "accepted_generation_id":intent.accepted_generation_id,
                        "conversation_id":intent.conversation_id})
            sub = await life.find_submission(db, uid, "send", key, current=apply)
            if sub:
                if sub.accepted_generation_id:
                    return await observed({"abandon_state":"accepted", "accepted_generation_id":sub.accepted_generation_id})
                return await observed(unknown)
            if not apply or not intent or not intent.prepared_at or not intent.window_until:
                return await observed(unknown)
            now = await life.db_now(db)
            if not intent.prepared_at < intent.window_until <= now < intent.expires_at:
                return await observed(unknown)
            if intent.draft_id:
                try:
                    row = await drafts.owned(db, uid, intent.draft_id, lock=True)
                except drafts.DraftError:
                    # 已过期、已清走的草稿不决定放弃，依据是锁内的首发身份。
                    row = None
                if row:
                    if row.request_id != key.encode() or row.bound_message_id or row.state == "bound":
                        return await observed(unknown)
                    drafts.revoke(row, "cancelled")
                    cleanup_id = row.draft_id
            intent.abandon_requested_at = intent.abandon_requested_at or now
            intent.abandoned_at = now
            await db.commit()
    except Exception:
        return unknown
    finally:
        if apply and db.in_transaction():
            await db.rollback()
    if cleanup_id:
        try:
            await drafts.cleanup(sessions, uid, cleanup_id)
        except Exception:
            # 撤销和清理计划已提交，定期清理可恢复。
            life.log.warning("chat draft cleanup deferred")
    return {"abandon_state":"abandoned"}
