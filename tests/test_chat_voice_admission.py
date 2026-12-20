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
REVISIONS = ("v11b_chat_voice_001", "v11c_chat_listening_001", "v11d_chat_draft_001", "v11e_chat_intent_001",
             "v11f_chat_group_001", "v11g_chat_origin_001", "v11h_chat_playback_001",
             "v11i_chat_delivery_001", "v11j_chat_view_001", "v11k_chat_timing_001", "v11l_chat_admin_001", "v11m_chat_meter_001", "v11n_chat_alert_001", "v11o_chat_cleanup_001")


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


async def start_window(case, key, row=None):
    sessions, _, client = case
    body = {"voice_draft_id":row.draft_id} if row else {}
    assert (await client.post(path(key)+"/prepare", json=body)).json()["code"] == 0
    async with sessions.begin() as db:
        intent = await identity.find(db, 1, key, current=True)
        intent.window_until -= timedelta(minutes=6)
        intent.prepared_at -= timedelta(minutes=6)


async def test_abandon_requires_proof(case,monkeypatch):
    sessions, storage, client = case
    unknown = {"abandon_state":"unverified"}
    async def decide(key):
        return (await client.post(path(key)+"/abandon", json={"elapsed":3600})).json()["data"]
    assert await decide("never") == unknown
    await client.post(path("young")+"/prepare",json={})
    assert await decide("young") == unknown
    await start_window(case,"lost")
    await start_window(case,"expired")
    async with sessions.begin() as db:
        intent = await identity.find(db, 1, "expired", current=True)
        intent.expires_at = datetime.utcnow() - timedelta(seconds=1)
        assert (await identity.abandon(db,2,"lost",apply=False,sessions=sessions)) == unknown
    assert await decide("expired") == unknown
    assert (await client.get(path("lost")+"/abandon")).json()["data"] == unknown
    with monkeypatch.context() as patch:
        patch.setattr(life,"find_submission",AsyncMock(side_effect=RuntimeError("offline")))
        assert await decide("lost") == unknown
    async with sessions() as db:
        assert (await identity.abandon(db,2,"lost",apply=True,sessions=sessions)) == unknown
    assert (await client.post(path("lost").replace("/send/","/resend/")+"/abandon")).status_code == 404
    assert await decide("lost") == {"abandon_state":"abandoned"}
    assert await decide("lost") == {"abandon_state":"abandoned"}
    assert (await client.get(path("lost"))).json()["data"]["admission_state"]=="not_found"
    with pytest.raises(life.AdmissionError):
        await send(case,"lost",content="迟到")
    assert (await client.post(path("lost")+"/prepare",json={})).json()["code"] == 10110
    assert not runtime.dispatch.called


@pytest.mark.parametrize("send_first",[True,False])
async def test_abandon_and_send_lock_order(case,monkeypatch,send_first):
    sessions, storage, client = case
    key = "race"
    row = await recording(case,key)
    await start_window(case,key,row)
    assert (await client.get(path(key)+"/abandon")).json()["data"] == {"abandon_state":"unverified"}
    locked, competing, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original = life.lock_user
    async def gate(db,uid):
        if locked.is_set():
            competing.set()
            return await original(db,uid)
        result = await original(db,uid)
        locked.set()
        await release.wait()
        return result
    monkeypatch.setattr(life,"lock_user",gate)
    async def cancel():
        return (await client.post(path(key)+"/abandon")).json()["data"]
    calls = [lambda:send(case,key,row.draft_id), cancel]
    if not send_first:
        calls.reverse()
    first = asyncio.create_task(calls[0]())
    try:
        await asyncio.wait_for(locked.wait(),3)
        second = asyncio.create_task(calls[1]())
        await asyncio.wait_for(competing.wait(),3)
    finally:
        release.set()
    a,b = await asyncio.gather(first,second,return_exceptions=True)
    receipt = b if send_first else a
    assert receipt["abandon_state"] == ("accepted" if send_first else "abandoned")
    assert (await client.get(path(key)+"/abandon")).json()["data"] == receipt == await cancel()
    assert (row.object_key in storage.bucket.data) == send_first
    async with sessions.begin() as db:
        for model in (ConversationLog,ChatGeneration,ChatVoiceMessage,ChatSubmission):
            assert await db.scalar(select(func.count()).select_from(model)) == int(send_first)
        draft = await db.get(VoiceDraft,row.draft_id)
        assert draft.state == ("bound" if send_first else "cancelled")
        assert draft.usage == {"seconds":2}
        assert (await identity.abandon(db,2,key,apply=False,sessions=sessions)) == {"abandon_state":"unverified"}
    if send_first:
        assert receipt["accepted_generation_id"] == a.generation_id
    else:
        assert isinstance(b,life.AdmissionError)
        async with sessions.begin() as db:
            intent = await identity.find(db,1,key,current=True)
            intent.expires_at = datetime.utcnow() - timedelta(days=40)
            await db.delete(await db.get(VoiceDraft,row.draft_id))
        with pytest.raises(life.AdmissionError):
            await send(case,key,row.draft_id)
        async with sessions() as db:
            with pytest.raises(life.AdmissionError):
                await life.admit(db,1,"send",key,content="迟到文字")
    assert runtime.dispatch.call_count == int(send_first)


async def terminate(case, admission, reason="llm_failed"):
    sessions = case[0]
    async with sessions.begin() as db:
        us = await life.lock_user(db,1)
        gen = await life.locked_generation(db,1,admission.generation_id)
        assert await life._terminal(db,us,gen,"failed",reason,await life.db_now(db))


async def test_capacity_tracks_only_current_formal_ids(case):
    sessions, _, client = case
    for n in range(5):
        old = await send(case,f"old{n}",content="已终结")
        await terminate(case,old)
    # 终结状态均不计数。新发与终结失败的旧行完全分开。
    for n in range(5):
        latest = await send(case,str(n),content="在途")
        assert (await send(case,str(n),content="在途")).repeated
        snapshot = (await client.get("/api/chat/resend-eligibility")).json()["data"]
        assert len(set(snapshot["pending_message_ids"])) == n+1
    with pytest.raises(life.AdmissionError) as err:
        await send(case,"sixth",content="第六条",channel="open")
    assert err.value.code == 10104
    status = (await client.get(path("0"))).json()["data"]
    assert status["effective_generation_id"] == latest.generation_id
    assert [r["id"] for r in status["carried_messages"]] == snapshot["pending_message_ids"]
    assert len(status["source_messages"]) == 1
    async with sessions() as db:
        rows = list(await db.scalars(select(ConversationLog).order_by(ConversationLog.sort_seq)))
        assert [r.delivery_status for r in rows] == ["failed_error"]*5 + ["pending_llm"]*5
        assert await db.scalar(select(func.count()).select_from(ChatGeneration)) == 10
    await terminate(case,latest)
    assert (await client.get("/api/chat/resend-eligibility")).json()["data"]["pending_message_ids"] == []


async def eligibility(case):
    return (await case[2].get("/api/chat/resend-eligibility")).json()["data"]


async def retry(case, key, target, channel="h5"):
    async with case[0]() as db:
        return await chat_service.submit(1, db, "resend", key, None, channel=channel,
            retry_target=(target["group_id"],target["group_version"]) if target else None)


async def test_groups_quota_stale_targets_and_ambiguous_open(case):
    from backend.models import ChatGroupAttempt
    from backend.models.chat_lifecycle import ChatResendQuota
    sessions, _, client = case
    a = await send(case,"a",content="只发语音说晚安")
    await terminate(case,a,"deadline_exceeded")
    original = await eligibility(case)
    assert original["group_id"] == a.generation_id and original["can_resend"]
    assert original == await eligibility(case)
    with pytest.raises(life.AdmissionError):
        await send(case,"bad",content=" ")
    assert original == await eligibility(case)
    assert (await client.post("/api/chat/resend",json={"client_resend_id":"missing"})).json()["code"] == 10107
    for index in range(2):
        choice = await eligibility(case)
        r = await retry(case,"ar"+str(index),choice)
        assert r.generation_id != a.generation_id and not r.repeated
        assert not (await eligibility(case))["can_resend"]
        assert (await retry(case,"ar"+str(index),original)).repeated
        await terminate(case,r)
    limited = await eligibility(case)
    assert not limited["can_resend"] and limited["group_id"]==a.generation_id
    with pytest.raises(life.AdmissionError) as exc:
        await retry(case,"ar3",limited)
    assert exc.value.code == 10105
    b = await send(case,"b",content="新的问题")
    assert not (await eligibility(case))["can_resend"]
    await terminate(case,b)
    target = await eligibility(case)
    assert target["can_resend"] and target["group_id"] == b.generation_id
    assert len(target["message_ids"]) == 1 and target["message_ids"] != original["message_ids"]
    assert (await retry(case,"ar0",original)).repeated
    for stale,channel in ((original,"h5"),(None,"open")):
        with pytest.raises(life.AdmissionError) as exc:
            await retry(case,"stale",stale,channel)
        assert exc.value.code==10107
    assert (await eligibility(case))==target
    rb = await retry(case,"br",target)
    supplement = await send(case,"b2",content="再补充一句")
    await terminate(case,supplement)
    assert (await retry(case,"br",target,channel="open")).repeated
    with pytest.raises(life.AdmissionError) as exc:
        await retry(case,"old-version",target)
    assert exc.value.code==10107
    refreshed = await eligibility(case)
    assert refreshed["group_id"]==b.generation_id and len(refreshed["message_ids"])==2
    assert target["group_version"]!=refreshed["group_version"]
    rb2 = await retry(case,"br2",refreshed)
    await terminate(case,rb2)
    with pytest.raises(life.AdmissionError) as exc:
        await retry(case,"br3",await eligibility(case))
    assert exc.value.code==10105
    async with sessions.begin() as db:
        groups = list(await db.scalars(select(ChatGroupAttempt)))
        assert len(groups)==7 and len({g.group_id for g in groups})==2
        quotas = list(await db.scalars(select(ChatResendQuota).order_by(ChatResendQuota.batch_sort_seq)))
        assert [q.accepted_count for q in quotas]==[2,2]
        assert (await db.get(ChatGroupAttempt,rb.generation_id)).group_id == b.generation_id
        assert (await db.get(ChatGroupAttempt,r.generation_id)).closed_by_generation_id == b.generation_id
        assert await db.scalar(select(func.count()).select_from(ConversationLog)) == 3
        for q in quotas:
            q.expires_at = datetime.utcnow()-timedelta(seconds=1)
            q.window_started_at -= timedelta(minutes=2)
    fresh = await eligibility(case)
    assert fresh["group_id"]==b.generation_id and fresh["can_resend"]
    with pytest.raises(life.AdmissionError):
        await retry(case,"stale2",original)
    await retry(case,"br4",fresh)
    async with sessions() as db:
        assert (await db.get(ChatResendQuota,(1,2))).accepted_count == 1


async def test_migration_keeps_current_group_and_window(case):
    from backend.models import ChatGroupAttempt
    from backend.models.chat_lifecycle import ChatResendQuota
    sessions, _, _ = case
    a = await send(case,"before",content="历史请求")
    await terminate(case,a)
    async with sessions.begin() as db:
        await db.execute(delete(ChatGroupAttempt))
        db.add(ChatResendQuota(user_id=1,batch_sort_seq=1,window_started_at=datetime.utcnow(),
                               expires_at=datetime.utcnow()+timedelta(minutes=1),accepted_count=1))
    async with sessions() as db:
        conn=await db.connection()
        for rev in reversed(REVISIONS[4:]):
            await conn.run_sync(migrate,rev,"downgrade")
        for rev in REVISIONS[4:]:
            await conn.run_sync(migrate,rev)
        await db.commit()
    async with sessions() as db:
        _, schema = await MemoryResetService(sessions,"isolated:voice",b"v"*32)._schema(db)
        assert "chat_group_attempt" in schema
        assert (await db.get(ChatGroupAttempt,a.generation_id)).operation=="legacy"
    r = await retry(case,"after",await eligibility(case))
    await terminate(case,r)
    assert not (await eligibility(case))["can_resend"]
    async with sessions() as db:
        assert (await db.get(ChatResendQuota,(1,1))).accepted_count==2


async def running(case,admission):
    from backend.models.visitor import VisitorChatFact
    sessions = case[0]
    async with sessions.begin() as db:
        conn = await db.connection()
        await conn.run_sync(lambda c: VisitorChatFact.__table__.create(c,checkfirst=True))
        gen = await db.get(ChatGeneration,admission.generation_id)
        gen.next_dispatch_at = datetime.utcnow() - timedelta(seconds=1)
    handle = await life.claim(1,admission.generation_id,sessions=sessions)
    assert handle
    return handle


async def success(case,handle):
    await life.commit_success(handle,str(uuid4()),messages=[{"content":"文字回复与链接"}],emotion={},
                              round_id=str(uuid4()),sessions=case[0])


async def failed_voice_request(case):
    from backend.models import ChatGroupAttempt
    a = await send(case,"a",content="只发语音说晚安")
    async with case[0].begin() as db:
        group = await db.get(ChatGroupAttempt,a.generation_id)
        group.requirement = {"voice_request":"voice_only","input_ids":[group.trigger_message_id]}
    await terminate(case,a,"deadline_exceeded")
    return a, await eligibility(case)


@pytest.mark.parametrize("change",[True,False])
async def test_retry_handover_and_late_result(case,change):
    from backend.models import ChatGroupAttempt
    from backend.models.chat_lifecycle import ChatLifecycleEffect, ChatResendQuota
    from backend.services.chat_groups import effective_trigger
    sessions = case[0]
    a, target = await failed_voice_request(case)
    with pytest.raises(life.AdmissionError):
        await retry(case,"open",None,channel="open")
    r = await retry(case,"retry",target)
    h = await running(case,r)
    b = await send(case,"b",content="改成文字，附上链接" if change else "再给我一个能点击的链接")
    with pytest.raises(life.LostOwnership):
        await success(case,h)
    assert not await life.fail(h,"llm_failed",sessions=sessions)
    async with sessions() as db:
        old = await db.get(ChatGeneration,r.generation_id)
        assert old.state=="superseded" and old.round_id is None
        assert await effective_trigger(db,1,old.generation_id) is None
        assert (await db.get(ChatGeneration,a.generation_id)).state=="failed"
        group = await db.get(ChatGroupAttempt,b.generation_id)
        assert group.previous_generation_id == r.generation_id
        assert group.requirement=={"voice_request":"voice_only","input_ids":target["message_ids"]}
        assert group.group_id==a.generation_id
        ids = (await life.read_status(db,1,"send","b",h5=True))["carried_messages"]
        assert [m["id"] for m in ids]==target["message_ids"]+[group.trigger_message_id]
        trigger = await effective_trigger(db,1,b.generation_id)
        assert trigger["message_id"]==ids[-1]["id"] and trigger["request_id"]=="b"
        assert (await db.get(ChatResendQuota,(1,1))).accepted_count==1
    if change:
        await success(case,await running(case,b))
    else:
        # 本步只注入“无可交付内容”终态，冲突语义与状态映射由 016 / 024 验证。
        await terminate(case,b)
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(ChatLifecycleEffect).where(
            ChatLifecycleEffect.effect_kind=="step6")) == int(change)
        assert await db.scalar(select(func.count()).select_from(ConversationLog).where(
            ConversationLog.role=="assistant")) == int(change)
        result = await life.read_status(db,1,"send","a")
        assert result["effective_generation_id"]==b.generation_id
        assert result["processing_state"]==("success" if change else "failed")
    assert (await retry(case,"retry",target)).repeated


@pytest.mark.parametrize("order",["before","failed","success","unknown"])
async def test_retry_terminal_or_b_before_retry(case,order):
    from backend.models import ChatGroupAttempt
    from backend.models.chat_lifecycle import ChatResendQuota
    a,target = await failed_voice_request(case)
    if order!="before":
        r = await retry(case,"retry",target)
        if order=="success":
            await success(case,await running(case,r))
        elif order=="failed":
            await terminate(case,r)
        else:
            h = await running(case,r)
            await life.prepare_commit(h,str(uuid4()),sessions=case[0])
            with pytest.raises(life.AdmissionError) as exc:
                await send(case,"b",content="新问题")
            assert exc.value.code==10110
            async with case[0]() as db:
                assert (await life.read_status(db,1,"send","a"))["effective_generation_id"]==r.generation_id
                assert not await life.find_submission(db,1,"send","b")
            return
    b = await send(case,"b",content="新问题")
    with pytest.raises(life.AdmissionError) as exc:
        await retry(case,"stale",target)
    assert exc.value.code==10107
    async with case[0]() as db:
        group = await db.get(ChatGroupAttempt,b.generation_id)
        assert group.group_id==b.generation_id and not group.requirement and not group.previous_generation_id
        old = await life.read_status(db,1,"send","a")
        assert old["processing_state"]==("success" if order=="success" else "failed")
        assert not old["can_resend"]
        assert len((await life.read_status(db,1,"send","b",h5=True))["carried_messages"])==1
        q = await db.get(ChatResendQuota,(1,1))
        assert (q.accepted_count if q else 0)==int(order!="before")
    assert (await send(case,"a",content="只发语音说晚安")).repeated
    await success(case,await running(case,b))
    assert not (await eligibility(case))["can_resend"]


async def test_interaction_binding_and_mixed_origins(case,monkeypatch):
    from backend.services.chat_voice_origin import H5Submission, admission_origin, author_reason, group_origins
    from backend.models import ChatGroupAttempt
    from backend.schemas.open_chat import OpenChatSendRequest
    sessions, _, client = case
    async def controlled_stream(*args):
        yield "data: {}\n\n"
    monkeypatch.setattr(chat,"_sse_chat_wait_bundle",controlled_stream)
    body = "两小时别发语音"
    for _ in range(2):
        resp = await client.post("/api/chat/send",json={"content":body,"client_message_id":"h"})
        assert resp.headers["content-type"].startswith("text/event-stream")
    assert runtime.dispatch.call_count == 1
    first = runtime.dispatch.call_args.args[1]
    raw = OpenChatSendRequest.model_validate({"content":"恢复","is_owner":True,"origin":"h5_interactive"})
    assert raw.model_dump()=={"content":"恢复"}
    opened = await send(case,"o",content=raw.content,channel="open")
    assert not opened.repeated
    assert (await send(case,"o",content=raw.content,channel="h5")).repeated
    assert (await client.post("/api/chat/send",json={"content":"x","is_owner":True})).status_code==422
    quoted = "用语音读出『不要发语音』"
    await client.post("/api/chat/send",json={"content":quoted,"client_message_id":"q"})
    current = runtime.dispatch.call_args.args[1]
    async with sessions() as db:
        assert await group_origins(db,2,current) == {}
        assert await group_origins(db,1,first) == {}
        origins = list((await group_origins(db,1,current)).values())
        assert [x.reason for x in origins] == ["verified","open_key_only","verified"]
        assert [x.fresh for x in origins] == [False,False,True]
        h,o,q = origins
        assert (h.user_id,h.order,h.original_generation_id)==(1,1,first)
        assert h.accepted_at == (await db.get(ChatGeneration,first)).accepted_at
        verified, reason = h.evidence(body,0,len(body))
        assert reason=="verified" and verified.order == 1 and verified.message_id==h.message_id
        assert h.evidence(body+"x",0,2)==(None,"message_mismatch")
        assert o.evidence("恢复",0,2)==(None,"open_key_only")
        assert q.evidence(quoted,quoted.index("不"),len(quoted)-1)==(None,"quotation")
        for kind in ("system","reported","automation","history","replay"):
            assert h.evidence(body,0,2,kind=kind)==(None,kind)
        assert (await db.get(ChatGroupAttempt,opened.generation_id)).origin=="open_key_only"
    assert admission_origin(1,"send","open","o",H5Submission(1,"o"))=="open_key_only"
    assert admission_origin(1,"send","internal","h",None)=="non_interactive"
    assert admission_origin(1,"send","h5","h",H5Submission(2,"h"))=="unverified"
    assert admission_origin(1,"send","h5","h",H5Submission(1,"other"))=="unverified"
    # 受控正向样本仅验证独立来源判定，不为真实 v1 入口注入本人凭据。
    assert author_reason("open","open_interactive")=="verified"
    assert author_reason("open","h5_interactive")=="open_key_only"
    await terminate(case,life.Admission(current,"q","send",False))
    r=await retry(case,"again",await eligibility(case))
    async with sessions() as db:
        assert (await db.get(ChatGroupAttempt,r.generation_id)).origin=="retry_reference"
        original=(await group_origins(db,1,r.generation_id)).values()
        assert len(original)==3 and all(not item.fresh for item in original)
        assert [x.accepted_at for x in original]==[x.accepted_at for x in origins]


@pytest.mark.parametrize("commit_unknown",[True,False])
async def test_expired_pending_checked_under_lock(case,commit_unknown):
    original = await send(case,"past",content="之前的问题")
    async with case[0].begin() as db:
        gen = await db.get(ChatGeneration,original.generation_id)
        gen.deadline_at = datetime.utcnow()-timedelta(seconds=1)
        if commit_unknown:
            gen.phase="commit_unknown"
            gen.commit_marker=str(uuid4())
    if commit_unknown:
        with pytest.raises(life.AdmissionError) as exc:
            await send(case,"later",content="后来")
        assert exc.value.code==10110
    else:
        fresh = await send(case,"later",content="后来")
        assert fresh.generation_id!=original.generation_id
    async with case[0]() as db:
        state = await life.read_status(db,1,"send","past",h5=True)
        assert state["effective_generation_id"] == original.generation_id
        assert state["processing_state"]==("unverified" if commit_unknown else "failed")
        assert state["status_reason"]==("commit_unknown" if commit_unknown else "deadline_exceeded")
        assert len(state["carried_messages"])==1
        assert not state["can_resend"]
