"""B01 的存储层断言和 N50 清单校验。"""
from datetime import datetime
from itertools import product
import os

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.models import ChatVoiceMessage, ConversationLog
from backend.services.chat_voice_messages import MessageMedia, read_message_media
from backend.services.memory_reset_policy import ORDER, POLICIES, unsettled
from backend.services.memory_reset_service import MemoryResetService
from backend.services.memory_runtime_service import MemoryControlError
from tests.chat_voice_support import isolated_db, migrate, resource, seed_legacy, voice_db

pytestmark = pytest.mark.asyncio
FORMS = [("text",), ("voice",), ("text", "voice")]


@pytest.mark.parametrize("inputs,outputs", product(FORMS, repeat=2))
async def test_round_one_row_per_bubble(voice_db, inputs, outputs):
    steps = [("user", t) for t in inputs] + [("assistant", t) for t in outputs]
    async with voice_db.begin() as db:
        for seq, (role, kind) in enumerate(steps, 1):
            msg = ConversationLog(user_id=1, role=role, content=str(seq), round_id="r1",
                                  message_type=kind, sort_seq=seq)
            db.add(msg)
            await db.flush()
            if kind == "voice":
                db.add(resource(msg))
    async with voice_db() as db:
        rows = (await db.scalars(sa.select(ConversationLog).order_by(ConversationLog.sort_seq))).all()
        assert [(r.role, r.message_type) for r in rows] == steps
        assert {r.round_id for r in rows} == {"r1"}
        assert [r.sort_seq for r in rows] == list(range(1, len(steps) + 1))
        assert len({r.id for r in rows}) == len(steps)
        for row in rows:
            meta = await read_message_media(db, 1, row.id)
            assert (meta.audio_id is not None) == (row.message_type == "voice")
            assert meta.heard_at is None
            assert await read_message_media(db, 2, row.id) is None


@pytest.mark.parametrize("case", ["duplicate", "cross_user", "text", "heard", "wrong_role", "delete"])
async def test_invalid_binding_is_rejected(voice_db, case):
    async with voice_db.begin() as db:
        msg = ConversationLog(user_id=1, role="user", content="测试", message_type="text" if case == "text" else "voice")
        db.add(msg)
        await db.flush()
        if case in ("duplicate", "delete"):
            db.add(resource(msg))
    attrs = {"cross_user": {"user_id": 2}, "heard": {"heard_at": datetime.utcnow()},
             "wrong_role": {"role": "assistant", "voice_version": "v"}}
    with pytest.raises(sa.exc.IntegrityError):
        async with voice_db.begin() as db:
            if case == "delete":
                await db.execute(sa.delete(ConversationLog))
            else:
                db.add(resource(msg, **attrs.get(case, {})))


@pytest.mark.parametrize("mysql", [False, True] if os.getenv("CHAT_VOICE_MYSQL") == "1" else [False])
async def test_legacy_migration_and_policy(mysql, monkeypatch):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    async with isolated_db(mysql) as engine:
        rev = "v11b_chat_voice_001"
        async with engine.begin() as conn:
            await conn.run_sync(seed_legacy)
            await conn.run_sync(migrate, rev)
            await conn.run_sync(migrate, rev, "downgrade")
            await conn.run_sync(migrate, rev)
            await conn.run_sync(migrate, "v11j_chat_view_001")
            await conn.run_sync(migrate, "v11j_chat_view_001", "downgrade")
            await conn.run_sync(migrate, "v11j_chat_view_001")
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        service = MemoryResetService(sessions, "isolated:voice", b"v"*32)
        async with sessions.begin() as db:
            assert await read_message_media(db, 1, 1) == MessageMedia("text", None, None, None)
            assert await db.scalar(sa.select(ConversationLog.content)) == "历史"
            _, schema = await service._schema(db)
            assert "chat_voice_message" in schema
            assert ORDER.index("chat_voice_message") < ORDER.index("conversation_log")
            for state in ("none", "pending", "failed", "deleted"):
                assert unsettled("chat_voice_message", {"cleanup_status":state}) == (state != "deleted")
            with monkeypatch.context() as patch:
                patch.delitem(POLICIES, "chat_voice_message")
                with pytest.raises(MemoryControlError, match="schema_table_not_allowlisted") as err:
                    await service._schema(db)
                assert err.value.code == 20126
            msg = ConversationLog(user_id=1, role="user", content="测试", message_type="voice")
            db.add(msg)
            await db.flush()
            db.add(resource(msg))
        with pytest.raises(sa.exc.IntegrityError):
            async with sessions.begin() as db:
                db.add(resource(msg))
        with pytest.raises(RuntimeError, match="仍有语音"):
            async with engine.begin() as conn:
                await conn.run_sync(migrate, rev, "downgrade")
