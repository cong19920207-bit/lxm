"""M3 真 MySQL 独立事务，存储和模型为本地替身。"""
import asyncio
import os
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, func
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.database import get_db
from backend.models import ChatSendIntent, ChatVoiceMessage, ConversationLog, VoiceDraft
from backend.models.chat_lifecycle import ChatGeneration, ChatGenerationMessage, ChatSubmission
from backend.routers import chat
from backend.services import chat_lifecycle as life, chat_lifecycle_runtime as runtime
from backend.services import chat_service, chat_send_identity as identity, chat_voice_drafts as drafts
from backend.services.chat_voice_storage import VoiceStorage
from backend.services.memory_reset_service import MemoryResetService
from backend.utils.auth_middleware import get_current_user
from tests.chat_voice_support import isolated_db, seed_legacy, migrate
from tests.test_chat_voice_storage import Bucket

pytestmark = [pytest.mark.asyncio, pytest.mark.skipif(os.getenv("CHAT_VOICE_MYSQL") != "1", reason="isolated MySQL opt in")]
REVISIONS = ("v11b_chat_voice_001", "v11c_chat_listening_001", "v11d_chat_draft_001", "v11e_chat_intent_001")


@pytest_asyncio.fixture
async def case(monkeypatch):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    async with isolated_db(True) as engine:
        async with engine.begin() as conn:
            await conn.run_sync(seed_legacy)
            for revision in REVISIONS:
                await conn.run_sync(migrate, revision)
            await conn.execute(delete(ConversationLog))
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        storage = VoiceStorage(Bucket(), "test")
        monkeypatch.setattr(drafts, "environment", lambda: "test")
        monkeypatch.setattr(VoiceStorage, "configured", lambda env: storage)
        monkeypatch.setattr(chat_service, "check_content", AsyncMock(return_value={"is_safe":True}))
        monkeypatch.setattr(runtime, "dispatch", Mock())
        for mod in (life, chat_service, chat, drafts):
            monkeypatch.setattr(mod, "async_session_maker", sessions)
        app = FastAPI()
        app.include_router(chat.router)
        async def db_dep():
            async with sessions() as db:
                yield db
        app.dependency_overrides[get_db] = db_dep
        app.dependency_overrides[get_current_user] = lambda: 1
        async with AsyncClient(transport=ASGITransport(app=app),base_url="http://test") as client:
            yield sessions, storage, client


async def recording(case, key, transcript="面试过了", **values):
    sessions, storage, _ = case
    ref = storage.upload("user", uuid4().bytes)
    now = datetime.utcnow()
    params = dict(user_id=1, draft_id=str(uuid4()), request_id=key.encode(), terminal="desktop",
                  environment="test", asr_ref="test", asr_revision=b"a"*32, config_version=1,
                  ticket_expires_at=now, created_at=now, expires_at=now+timedelta(minutes=10), state="ready",
                  samples=16001, transcript=transcript, cues=[], audio_id=ref.audio_id, object_key=ref.object_key,
                  sha256=ref.sha256, byte_size=ref.byte_size, usage={"seconds":2})
    row = VoiceDraft(**{**params, **values})
    async with sessions.begin() as db:
        db.add(row)
    return row


async def send(case, key, did=None, content=None, uid=1, channel="h5"):
    async with case[0]() as db:
        return await chat_service.submit(uid, db, "send", key, None, content=content, voice_draft_id=did, channel=channel)


def path(key):
    return "/api/chat/submissions/send/" + life.encode_request_id(key)


async def test_concurrent_replay_mixed_order(case):
    sessions, storage, client = case
    key = "/空 ID%"
    first = await recording(case, key)
    did = first.draft_id
    a, b = await asyncio.gather(send(case, key, did), send(case, key, did))
    assert a.generation_id == b.generation_id and a.repeated != b.repeated
    status = (await client.get(path(key))).json()["data"]
    assert status["admission_state"] == "accepted" and status["processing_state"] == "pending"
    assert "面试过了" not in str(status) and first.object_key not in str(status)
    assert runtime.dispatch.call_count == 1
    async with sessions.begin() as db:
        item = (await db.scalars(select(ChatVoiceMessage))).one()
        row = await db.get(VoiceDraft, did)
        assert row.state == "bound" and row.bound_message_id == item.conversation_id
        assert item.sha256 == first.sha256 and item.duration_ms == 1001 and not row.object_key
        await db.delete(row)
    storage.bucket.acl = "public"
    assert (await send(case, key, did)).repeated
    storage.bucket.acl = "private"
    other = await recording(case, key)
    for draft, text in ((other.draft_id, None), (None, "面试过了")):
        with pytest.raises(life.AdmissionError) as exc:
            await send(case, key, draft, text)
        assert exc.value.code == 10109
    text = await send(case, "link", content="要链接")
    assert (await send(case, "link", content=" 要链接 ")).repeated
    async with sessions() as db:
        members = (await db.scalars(select(ConversationLog).join(ChatGenerationMessage,
            ChatGenerationMessage.conversation_id == ConversationLog.id).where(
            ChatGenerationMessage.generation_id == text.generation_id).order_by(ChatGenerationMessage.ordinal))).all()
        assert [(m.content,m.message_type,m.sort_seq) for m in members] == [("面试过了","voice",1),("要链接","text",2)]
    third = await recording(case, "third")
    assert not (await send(case, "third", third.draft_id)).repeated
    with pytest.raises(life.AdmissionError) as exc:
        await send(case, "fourth", third.draft_id)
    assert exc.value.code == 10109
    assert runtime.dispatch.call_count == 3


async def test_validity_safety_and_locked_recheck(case, monkeypatch):
    sessions, storage, client = case
    row = await recording(case, "a", "你是机器人吗")
    for bad in ({}, {"voice_draft_id":row.draft_id}, {"content":"xx","voice_draft_id":row.draft_id},
                {"object_key":"x"}, {"transcript":"伪造"}, {"duration_ms":1}):
        assert (await client.post("/api/chat/send",json=bad)).status_code == 422
    for i, fields in enumerate([dict(expires_at=datetime.utcnow()),dict(transcript=" "),dict(transcript="字"*2001),
                                dict(state="retryable"), dict(sha256="a"*64),dict(user_id=2)]):
        key = str(i)
        bad = await recording(case,key,**fields)
        with pytest.raises(life.AdmissionError):
            await send(case,key,bad.draft_id)
    storage.bucket.acl = "public"
    with pytest.raises(life.AdmissionError):
        await send(case,"a",row.draft_id)
    storage.bucket.acl = "private"
    chat_service.check_content.return_value = {"is_safe":False}
    with pytest.raises(life.AdmissionError) as exc:
        await send(case,"a",row.draft_id)
    assert exc.value.code == 10101
    async def alter(text):
        async with sessions.begin() as db:
            draft = await db.get(VoiceDraft,row.draft_id)
            draft.transcript = "内容改变"
        return {"is_safe":True}
    with monkeypatch.context() as patch:
        patch.setattr(chat_service,"check_content",alter)
        with pytest.raises(life.AdmissionError):
            await send(case,"a",row.draft_id)
    assert not runtime.dispatch.called
    chat_service.check_content.return_value = {"is_safe":True}
    good = await recording(case,"good","你是机器人吗")
    await send(case,"good",good.draft_id)
    async with sessions() as db:
        message = (await db.scalars(select(ConversationLog))).one()
        assert message.persona_risk_flag and message.persona_risk_type=="identity_challenge"


async def test_preparation_and_schema(case):
    sessions, _, client = case
    async with sessions() as db:
        _, schema = await MemoryResetService(sessions,"isolated:voice",b"v"*32)._schema(db)
        assert "chat_send_intent" in schema
    row = await recording(case,"voice")
    for key, body in (("text",{}), ("voice",{"voice_draft_id":row.draft_id})):
        endpoint = path(key)+"/prepare"
        assert (await client.post(endpoint,json={**body, "elapsed":241})).status_code == 422
        a = (await client.post(endpoint,json=body)).json()["data"]
        b = (await client.post(endpoint,json=body)).json()["data"]
        assert a == b and a["window_until"] > a["prepared_at"]
        assert (await client.get(path(key))).json()["data"]["admission_state"] == "not_found"
        async with sessions() as db:
            assert await identity.find(db,2,key) is None
            assert not await db.scalar(select(func.count()).select_from(ConversationLog))
            assert not await db.scalar(select(func.count()).select_from(ChatGeneration))
            assert not await db.scalar(select(func.count()).select_from(ChatSubmission))
    assert (await client.post(path("voice")+"/prepare",json={})).json()["code"] == 10109
    await send(case,"voice",row.draft_id)
    await send(case,"text",content="你好")
    async with sessions() as db:
        intents = (await db.scalars(select(ChatSendIntent))).all()
        assert len(intents)==2 and all(i.accepted_generation_id and i.conversation_id for i in intents)


async def test_send_endpoint_status_before_sse_meta(case, monkeypatch):
    sessions, _, client = case
    row = await recording(case, "early")
    started = asyncio.Event()
    async def waiting(*args):
        started.set()
        await asyncio.Event().wait()
    monkeypatch.setattr(chat_service, "await_bundle_payload", waiting)
    task = asyncio.create_task(client.post("/api/chat/send", json={
        "voice_draft_id":row.draft_id, "client_message_id":"early"}))
    try:
        await asyncio.wait_for(started.wait(), 3)
        response = (await client.get(path("early"))).json()["data"]
        assert not task.done() and response["admission_state"] == "accepted"
        assert response["accepted_generation_id"] and response["source_messages"][0]["id"]
    finally:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
    assert (await send(case, "early", row.draft_id)).repeated
