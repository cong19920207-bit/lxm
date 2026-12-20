"""C06、N01、N02、N39、N40、N87、N88。表格时间以北京为准。"""
from datetime import datetime, time, timedelta
import os

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.models import ChatVoiceListening, ConversationLog
from backend.services.chat_voice_listening import Source, Timing, apply_listening, read_listening
from backend.services.memory_reset_policy import ORDER
from backend.services.memory_reset_service import MemoryControlError, MemoryResetService
from tests.chat_voice_support import isolated_db, migrate, seed_legacy, voice_db

pytestmark = pytest.mark.asyncio


def at(h, m=0, s=0):
    return datetime(2026, 12, 18) + timedelta(hours=h-8, minutes=m, seconds=s)


def src(i, h=10, m=0):
    return Source(i, i, at(h, m), "h5" if i != 3 else "open", (1, 4))


@pytest_asyncio.fixture
async def db(voice_db):
    async with voice_db.kw["bind"].begin() as conn:
        await conn.run_sync(migrate, "v11c_chat_listening_001")
    async with voice_db.begin() as db:
        db.add_all([ConversationLog(id=i, user_id=1, role="user", content="示例发言", sort_seq=i)
                    for i in range(1, 8)])
        await db.flush()
        yield db


@pytest.mark.parametrize("timing,deadline,kind", [
    (None, at(10,30), "default"), (Timing(src(1)), at(10,30), "default"),
    (Timing(src(1), timedelta(hours=2)), at(12), "duration"),
    (Timing(src(1), timedelta(hours=27)), at(37), "duration"),
    (Timing(src(1), until=time(17)), at(17), "until"),
])
async def test_inclusive_start_exclusive_deadline(db, timing, deadline, kind):
    event = await apply_listening(db, 1, "g", "disable", src(1), timing, now=at(10))
    assert (event.time_kind, event.expires_at, event.starts_at) == (kind, deadline, at(10))
    if kind == "duration":
        assert event.sources["duration_seconds"] == (deadline - at(10)).total_seconds()
    if kind == "until":
        assert event.sources["until"] == "17:00:00"
    assert event.sources["action"] == {"channel":"h5", "span":[1,4]}
    assert (await read_listening(db, 1, now=at(10))).restricted
    assert not (await read_listening(db, 2, now=at(10))).restricted
    await apply_listening(db, 1, "g", "keep", None, now=at(10,15))
    for instant in (at(10,15), deadline - timedelta(seconds=1)):
        assert (await read_listening(db, 1, now=instant)).expires_at == deadline
    for instant in (deadline, deadline + timedelta(minutes=5)):
        assert not (await read_listening(db, 1, now=instant)).restricted


@pytest.mark.parametrize("explicit,account,h,source", [
    ("Asia/Tokyo","UTC",16,"explicit"), (None,"UTC",25,"account"), (None,None,17,"beijing"),
])
async def test_timezone_then_expired_replay(db, explicit, account, h, source):
    timing = Timing(src(1), until=time(17), explicit_zone=explicit)
    event = await apply_listening(db, 1, "g", "disable", src(1), timing, account_zone=account, now=at(10))
    assert (event.timezone_source, event.expires_at) == (source, at(h))
    again = await apply_listening(db, 1, "g", "disable", src(1), timing, now=at(35))
    assert again.id == event.id and not (await read_listening(db, 1, now=at(35))).restricted


@pytest.mark.parametrize("checked", [at(17), at(17,30), at(41)])
@pytest.mark.parametrize("prior", [True, False])
async def test_expired_never_renews(db, checked, prior):
    if prior:
        await apply_listening(db, 1, "g", "disable", src(1), Timing(src(1), timedelta(days=2)), now=at(10))
    trigger = src(2, 17, 30) if checked == at(17,30) else src(2)
    applied = await apply_listening(db, 1, "h", "disable", trigger, Timing(trigger, until=time(17)), now=checked)
    assert not applied.applied and applied.outcome == "expired"
    assert (await read_listening(db, 1, now=checked)).expires_at == (at(58) if prior else None)


async def test_extend_replay_restore_and_late_action(db):
    await apply_listening(db, 1, "g", "disable", src(1), now=at(10))
    later = src(3, 10, 20)
    for instant in (at(10,20), at(10,24)):
        changed = await apply_listening(db, 1, "h", "disable", later, now=instant)
        assert changed.expires_at == at(10,50)
    assert changed.sources["action"]["channel"] == "open"
    assert await db.scalar(sa.select(sa.func.count()).select_from(ChatVoiceListening)) == 2
    await apply_listening(db, 1, "j", "restore", src(4,10,25), now=at(10,25))
    late = await apply_listening(db, 1, "old", "disable", src(2,10,5), now=at(10,26))
    assert not late.applied
    assert not (await read_listening(db, 1, now=at(10,26))).restricted


async def test_change_of_mind_and_repeated_evidence(db):
    for instant in (at(10), at(10,10)):
        event = await apply_listening(db, 1, "g", "disable", src(1), Timing(src(1), timedelta(hours=2)), now=instant)
        assert event.expires_at == at(12)
    plain = await apply_listening(db, 1, "g2", "disable", src(2,10,15), now=at(10,15))
    assert plain.expires_at == at(12)
    new = src(3,10,20)
    await apply_listening(db, 1, "g3", "disable", new, Timing(new, timedelta(minutes=10), correction=True),
                          now=at(10,20))
    assert (await read_listening(db, 1, now=at(10,20))).expires_at == at(10,30)
    await apply_listening(db, 1, "g4", "restore", src(4,10,25), now=at(10,25))
    assert not (await read_listening(db, 1, now=at(10,25))).restricted


async def test_same_group_supplement_changes_only_original_deadline(db):
    await apply_listening(db, 1, "g", "disable", src(1), now=at(10))
    second = Timing(src(2,10,1), timedelta(hours=2))
    other = await apply_listening(db, 1, "other", "disable", src(1), Timing(src(5,10,1), timedelta(days=1)), now=at(10,1))
    assert not other.applied
    event = await apply_listening(db, 1, "g", "disable", src(1), second, now=at(10,1))
    assert (event.action_at, event.time_at, event.expires_at) == (at(10),at(10,1),at(12))
    updated = Timing(src(3,10,2), timedelta(minutes=10), correction=True, from_now=True)
    event = await apply_listening(db, 1, "g", "disable", src(1), updated, now=at(10,3))
    assert (event.starts_at, event.expires_at) == (at(10), at(10,12))
    await apply_listening(db, 1, "g", "restore", src(4,10,4), now=at(10,4))
    await apply_listening(db, 1, "g", "disable", src(1), second, now=at(10,5))
    await apply_listening(db, 1, "g", "disable", src(1), Timing(src(6,10,5), timedelta(hours=3)), now=at(10,5))
    assert not (await read_listening(db, 1, now=at(10,5))).restricted


async def test_midnight_uses_date_of_time_evidence(db):
    event = await apply_listening(db, 1, "g", "disable", src(1,23,59),
                                  Timing(src(2,24,1), until=time(17)), now=at(24,2))
    assert event.expires_at == at(41)


@pytest.mark.parametrize("mysql", [False,True] if os.getenv("CHAT_VOICE_MYSQL") == "1" else [False])
async def test_policy_after_chain(mysql, monkeypatch):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    async with isolated_db(mysql) as engine:
        async with engine.begin() as conn:
            await conn.run_sync(seed_legacy)
            await conn.run_sync(migrate, "v11b_chat_voice_001")
            await conn.run_sync(migrate, "v11c_chat_listening_001")
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions.begin() as db:
            await apply_listening(db, 1, "g", "disable", src(1), now=at(10))
        service = MemoryResetService(sessions, "isolated:voice", b"v"*32)
        async with sessions() as db:
            # v11c 缺少正式语音的首次查看时间，不能提前放行 S15。
            with pytest.raises(MemoryControlError, match="schema_columns_not_allowlisted"):
                await service._schema(db)
        async with engine.begin() as conn:
            await conn.run_sync(migrate, "v11j_chat_view_001")
        async with sessions() as db:
            assert (await read_listening(db, 1, now=at(10))).expires_at == at(10,30)
            _, schema = await service._schema(db)
            assert "chat_voice_listening" in schema
            assert ORDER.index("chat_voice_listening") < ORDER.index("conversation_log")
