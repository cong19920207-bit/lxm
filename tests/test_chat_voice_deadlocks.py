"""Chat transactions against isolated MySQL. No live speech, LLM or storage calls."""
import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from backend.models import ConversationLog, User, VoiceUsage
from backend.models.chat_lifecycle import ChatGeneration
from backend.models.memory_control import MemoryRuntimeFence
from backend.services import chat_lifecycle as life, chat_voice_drafts as drafts
from backend.services import chat_voice_synthesis as synth, chat_voice_usage as usage
from backend.services.chat_voice_delivery import Delivery
from backend.services.memory_business_guard import guard_business_write
from tests.test_chat_voice_delivery import check, commit
from tests.test_chat_voice_drafts import create
from tests.test_chat_voice_synthesis import (
    COMFORT, HAPPY, REMIND, Provider, attempt_for, cap, case, credentials, mysql, published, verified,
)

pytestmark = [pytest.mark.asyncio, mysql]


@pytest.mark.parametrize("entry", ["chat", "draft"])
async def test_pet_owner_can_finish_while_voice_waits_for_same_account(case, monkeypatch, published, entry):
    sessions = case[0]
    env = "isolated:voice-locks"
    async with sessions.begin() as db:
        db.add(MemoryRuntimeFence(environment_id=env, target_epoch=1, target_fingerprint=b"x"*32, mode="active"))
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", env)
    monkeypatch.setattr(drafts, "load_published", AsyncMock(return_value=published))
    monkeypatch.setattr(drafts, "verification", AsyncMock(return_value=verified(published)))

    async def voice():
        if entry == "draft":
            return (await create(sessions))["state"]
        async with sessions.begin() as db:
            return (await life.lock_user(db, 1)).user_id

    # A pet writer holds the account, then validates the runtime fence at flush.
    # Wait for an actual InnoDB waiter, not an assumed scheduling delay.
    async with asyncio.timeout(6):
        async with sessions.begin() as pet:
            await pet.scalar(select(User.id).where(User.id == 1).with_for_update())
            waiting = asyncio.create_task(voice())
            try:
                while not await pet.scalar(text("""
                    SELECT COUNT(*) FROM performance_schema.data_locks
                    WHERE OBJECT_SCHEMA=DATABASE() AND OBJECT_NAME='users' AND LOCK_STATUS='WAITING'
                """)):
                    if waiting.done():
                        pytest.fail(f"voice did not wait for account: {waiting.result()}")
                    await asyncio.sleep(.01)
                await guard_business_write(pet)
            except BaseException:
                await pet.rollback()
                await asyncio.gather(waiting, return_exceptions=True)
                raise
        assert await waiting == ("receiving" if entry == "draft" else 1)


async def deadlock(db):
    await db.execute(text("SIGNAL SQLSTATE '40001' SET MYSQL_ERRNO=1213, MESSAGE_TEXT='test deadlock'"))


async def test_admission_known_rollback_at_commit_creates_one_user_message(case, monkeypatch):
    async with case[0]() as db:
        original = db.commit
        first = True

        async def interrupted_commit():
            nonlocal first
            if first:
                first = False
                await deadlock(db)
            await original()

        monkeypatch.setattr(db, "commit", interrupted_commit)
        admitted = await life.admit(db, 1, "send", "one-request", content="你好")
    async with case[0]() as db:
        repeat = await life.admit(db, 1, "send", "one-request", content="你好")
        assert repeat.repeated and repeat.generation_id == admitted.generation_id
        assert list(await db.scalars(select(ConversationLog.content))) == ["你好"]


async def test_real_innodb_victim_recovers_same_synthesis_receipt(case, cap, published, monkeypatch):
    """Force an unrelated lock inversion after guard() to exercise real InnoDB rollback."""
    attempt = await attempt_for(case, cap, published, monkeypatch)
    provider = Provider(1030)
    original = usage.record
    started = asyncio.Event()
    calls = []

    async def compete(db, item):
        calls.append(item.call_id)
        if len(calls) == 1:
            started.set()
            await db.scalar(select(User.id).where(User.id == 2).with_for_update())
        await original(db, item)

    monkeypatch.setattr(usage, "record", compete)
    async with asyncio.timeout(8):
        async with case[0].begin() as peer:
            await peer.scalar(select(User.id).where(User.id == 2).with_for_update())
            # Make the peer more expensive to undo than the receipt writer.
            peer.add_all(User(username=f"peer{i}", password_hash="fixture") for i in range(12))
            await peer.flush()
            running = asyncio.create_task(synth.synthesize(attempt, client=provider, storage=case[1]))
            await started.wait()
            await peer.scalar(select(User.id).where(User.id == 1).with_for_update())
        clips = await running
    assert len(calls) == 2 and calls[0] == calls[1]
    assert len(provider.calls) == len(case[1].bucket.data) == 1
    assert await commit(Delivery(attempt, None, clips, True)) == "success"
    await check(case, attempt, ["voice"])


async def test_two_receipts_rollback_independently_without_repeating_tts_or_upload(case, cap, published, monkeypatch):
    attempt = await attempt_for(case, cap, published, monkeypatch, items=(REMIND, HAPPY, COMFORT))
    provider = Provider(1050, 2080)
    original = usage.record
    interrupted = set()

    async def interrupt_first_write(db, item):
        await original(db, item)
        if item.kind == "tts" and item.call_id not in interrupted:
            interrupted.add(item.call_id)
            await deadlock(db)

    monkeypatch.setattr(usage, "record", interrupt_first_write)
    clips = await synth.synthesize(attempt, client=provider, storage=case[1])
    assert await commit(Delivery(attempt, None, clips, True)) == "success"
    data = await check(case, attempt, ["text", "voice", "voice"])
    async with case[0]() as db:
        receipts = list(await db.scalars(select(VoiceUsage.call_id).where(VoiceUsage.kind == "tts")))
    assert len(interrupted) == len(receipts) == len(provider.calls) == len(case[1].bucket.data) == 2
    assert interrupted == set(receipts) == {c["call_id"] for c in data["synthesis"]["calls"].values()}


async def test_deadlock_while_recording_failure_does_not_leave_pending(case, cap, published, monkeypatch):
    attempt = await attempt_for(case, cap, published, monkeypatch)
    original = life._message_terminal
    remaining = 2

    async def interrupted(db, *args, **kwargs):
        nonlocal remaining
        await original(db, *args, **kwargs)
        if remaining:
            remaining -= 1
            await deadlock(db)

    monkeypatch.setattr(life, "_message_terminal", interrupted)
    assert await life.fail(attempt.handle, "llm_failed", sessions=case[0])
    data = await check(case, attempt, [])
    assert remaining == 0 and data["terminal"]["reason"] == "llm_failed"
    assert data["terminal"]["retryable"]


async def test_commit_deadlock_reuses_prepared_marker_and_only_dispatches_once(case, cap, published, monkeypatch):
    attempt = await attempt_for(case, cap, published, monkeypatch)
    provider = Provider(1500)
    clips = await synth.synthesize(attempt, client=provider, storage=case[1])
    markers, dispatched = [], []

    async def after_cas(db):
        gen = await db.get(ChatGeneration, attempt.handle.generation_id)
        markers.append((gen.commit_marker, gen.round_id))
        if len(markers) == 1:
            await deadlock(db)

    delivery = Delivery(attempt, None, clips, True)
    assert await commit(delivery, after_cas=after_cas, callback=lambda: dispatched.append(True)) == "success"
    assert len(markers) == 2 and markers[0] == markers[1]
    assert len(dispatched) == len(provider.calls) == len(case[1].bucket.data) == 1
    await check(case, attempt, ["voice"])


@pytest.mark.parametrize("code, expected", [(1213, 3), (1062, 1)])
async def test_heartbeat_retries_only_deadlocks_and_is_bounded(case, cap, published, monkeypatch, code, expected):
    attempt = await attempt_for(case, cap, published, monkeypatch)
    transactions = []
    original = life.lock_user

    async def broken(db, uid):
        await original(db, uid)
        transactions.append(db)
        await db.execute(text(f"SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO={code}, MESSAGE_TEXT='injected'"))

    monkeypatch.setattr(life, "lock_user", broken)
    with pytest.raises(DBAPIError) as exc:
        await life.renew(attempt.handle, sessions=case[0])
    assert exc.value.orig.args[0] == code
    assert len(transactions) == len(set(transactions)) == expected
    assert all(not db.in_transaction() for db in transactions)
