"""M1 跨步骤验证。所有发布行、语音、用户及外部服务都隔离在测试内。"""
import secrets
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.models import AdminConfig, ChatVoiceMessage
from backend.services.chat_voice_capabilities import CONFIG_KEY, decide, load_published
from backend.services.chat_voice_messages import read_message_media
from backend.services.chat_voice_storage import AccessDenied, VoiceAccess, VoiceStorage, revoke
from tests.chat_voice_support import migrate, seed_legacy
from tests.test_chat_voice_capabilities import CONTEXT, config, credentials, row, sessions, verified
from tests.test_chat_voice_storage import Bucket, bind
from tests.test_chat_voice_tts import Capture, complete, fixture_audio


@pytest.mark.asyncio
async def test_closed_for_new_output_does_not_revoke_owned_media(sessions):
    # 配置夹具已有 admin_config，只接入本例依赖的语音表修订。
    async with sessions.kw["bind"].begin() as conn:
        await conn.run_sync(seed_legacy)
        await conn.run_sync(migrate, "v11b_chat_voice_001")
        await conn.run_sync(migrate, "v11c_chat_listening_001")
        await conn.run_sync(migrate, "v11j_chat_view_001")
        await conn.run_sync(migrate, "v11m_chat_meter_001")
        await conn.run_sync(migrate, "v11o_chat_cleanup_001")
    async with sessions.begin() as db:
        initial = row(CONFIG_KEY, 5, config())
        db.add(initial)
    published = await load_published("test", sessions)
    proof = verified(published)
    cap = decide(published, CONTEXT, proof)
    wire = Capture(complete(fixture_audio("sine=f=300")))
    reply = await wire.api.synthesize(cap, "测试", "happy", timeout=2)
    assert reply.outcome == "success" and reply.billed_chars == 16
    storage = VoiceStorage(Bucket(), "test")
    ref = storage.upload("assistant", reply.audio)
    await bind(sessions, ref)
    proxy = VoiceAccess(sessions, storage, secrets.token_bytes(32), AsyncMock(return_value=True))
    async with sessions.begin() as db:
        (await db.get(AdminConfig, initial.id)).is_active = False
        db.add(row(CONFIG_KEY, 6, config(True, False)))
        audio = await db.get(ChatVoiceMessage, ref.audio_id)
        audio.duration_ms = reply.duration_ms
        audio.source, audio.voice_version = reply.model, cap.voice.voice_version
        message_id = audio.conversation_id
    new_cap = decide(await load_published("test", sessions), CONTEXT, proof)
    assert new_cap.can_record and not new_cap.can_reply
    with pytest.raises(ValueError):
        await wire.api.synthesize(new_cap, "测试", timeout=2)
    assert len(wire.requests) == 1
    ticket = await proxy.issue(1, ref.audio_id)
    assert (await proxy.read(1, ticket)).data == reply.audio
    async with sessions.begin() as db:
        assert (await read_message_media(db, 1, message_id)).duration_ms == reply.duration_ms
        await revoke(db, 1, ref.audio_id)
    with pytest.raises(AccessDenied):
        await proxy.read(1, ticket, (1, 3))
    async with sessions() as db:
        assert (await read_message_media(db, 1, message_id)).audio_id is None
