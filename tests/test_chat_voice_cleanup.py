"""N50/C16/N97/N98。只在隔离数据和内存对象桶验证原授权范围。"""
from dataclasses import asdict
from datetime import datetime,timedelta
import os
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select

from backend.models import ChatGroupAttempt, ChatVoiceMessage, VoiceDraft, VoiceCleanup, ConversationLog
from backend.models.admin_operation_log import AdminOperationLog
from backend.models.memory_control import MemoryRuntimeFence
from backend.models.memory_backfill import MemoryResetItem
from backend.services import chat_voice_cleanup as clean
from backend.services.chat_voice_storage import revoke, VoiceStorage, VoiceAccess, AccessDenied
from backend.services.memory_reset_service import MemoryResetService,REQUIRED_SEALS,MemoryControlError
from tests.chat_ops_support import seed,AID,UID,GID
from tests.chat_voice_admin_support import admin_app
from tests.test_chat_voice_storage import Bucket,bind
from tests.chat_voice_support import migrate
from tests.test_chat_voice_admission import case,recording
from tests.test_chat_voice_projection import build,cap,published,credentials,mysql
from tests.test_chat_voice_access import auth,grant,issue,read

URL="/api/admin/chat-voice/cleanup"


@pytest.mark.asyncio
@mysql
async def test_m10_empty_roundtrip_and_block_nonempty_downgrade(case,monkeypatch):
    from backend.services.memory_reset_policy import ORDER
    from sqlalchemy import inspect
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    maker,store,_=case
    chain=["v11l_chat_admin_001","v11m_chat_meter_001","v11n_chat_alert_001","v11o_chat_cleanup_001"]
    assert chain[-1] in ScriptDirectory.from_config(Config("alembic.ini")).get_heads()
    async with maker.kw["bind"].begin() as conn:
        for rev in reversed(chain):
            await conn.run_sync(migrate,rev,"downgrade")
        for rev in chain:
            await conn.run_sync(migrate,rev)
        def indexes(c):
            inspector=inspect(c)
            return {i["name"] for name in ("chat_voice_admin_audit","chat_voice_usage","chat_voice_alert",
                "chat_voice_cleanup") for i in inspector.get_indexes(name)}
        assert {"ix_voice_audit_env_at","ix_chat_usage_at","ix_chat_alert_env_at","ix_chat_cleanup_due"}<=await conn.run_sync(indexes)
    assert ORDER.index("chat_voice_cleanup")<ORDER.index("chat_voice_message")<ORDER.index("conversation_log")
    ref=store.upload("assistant",b"kept")
    await bind(maker,ref)
    async with maker.begin() as db:
        await revoke(db,1,ref.audio_id)
    async with maker.kw["bind"].begin() as conn:
        with pytest.raises(RuntimeError,match="禁止直接回退"):
            await conn.run_sync(migrate,chain[-1],"downgrade")
    assert ref.object_key in store.bucket.data


async def maintenance(case):
    maker=case[0]
    async with maker.begin() as db:
        db.add(MemoryRuntimeFence(environment_id="isolated:voice",target_epoch=1,
            target_fingerprint=b"x"*32,mode="active"))
    runner=MemoryResetService(maker,"isolated:voice",b"x"*32)
    scope=await runner.preview(resources=[])
    authorization=dict(run_id=str(uuid4()),operator_id=1,environment_id="isolated:voice",
        manifest_hash=scope["manifest_hash"],seals={k:"a"*64 for k in REQUIRED_SEALS})
    return runner,scope,authorization


@pytest.mark.asyncio
@mysql
async def test_h5_full_schema_still_blocks_unauthorized_table(case,monkeypatch,cap):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    await build(case,cap,monkeypatch,input_kind="voice",output_kind="voice")
    from backend.services.memory_reset_policy import POLICIES
    from sqlalchemy import inspect
    async with case[0]() as db:
        names=await (await db.connection()).run_sync(lambda c:inspect(c).get_table_names())
        assert set(names)-set(POLICIES)=={"h5_visitor_chat_fact"}
    with pytest.raises(MemoryControlError,match="schema_table_not_allowlisted"):
        await maintenance(case)
    async with case[0]() as db:
        assert list(await db.scalars(select(ChatVoiceMessage.availability)))==["available","available"]


@pytest.mark.asyncio
@mysql
async def test_s15_full_sequence_and_recovery(case,monkeypatch):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    maker,store,_=case
    unrelated=store.upload("assistant",b"other account object outside database")
    for role in ("user","assistant"):
        await bind(maker,store.upload(role,b"audio"))
    async with maker.begin() as db:
        now=datetime.utcnow()
        db.add(clean.Intent(user_id=1,request_id=b"local-intent",prepared_at=now,expires_at=now))
    d=await recording(case,"pending")
    proxy=VoiceAccess(maker,store,os.urandom(32),AsyncMock(return_value=True))
    async with maker() as db:
        ids=list(await db.scalars(select(ChatVoiceMessage.audio_id)))
    tickets=[await proxy.issue(1,aid) for aid in ids]
    runner,scope,authz=await maintenance(case)
    assert (await runner.execute(scope))["dry_run"]
    assert {x["audio"] for x in scope["chat_voice"]["objects"]}==set(ids+[d.audio_id])
    assert len(ids)==2 and len(store.bucket.data)==4
    with pytest.raises(MemoryControlError,match="authorization"):
        await runner.execute(scope|{"chat_voice":{}},authz)
    physical=[]
    remove=store.bucket.delete_object
    def delete(key):
        physical.append(key)
        if len(physical)==2:
            raise OSError("simulated failure")
        remove(key)
    monkeypatch.setattr(store.bucket,"delete_object",delete)
    with pytest.raises(MemoryControlError,match="delete_unconfirmed"):
        await runner.execute(scope,authz)
    async with maker() as db:
        jobs=list(await db.scalars(select(VoiceCleanup)))
        assert len(jobs)==3 and sum(j.status=="failed" for j in jobs)==1
        assert sum(j.status=="deleted" for j in jobs)==1
        for aid in ids:
            row=await db.get(ChatVoiceMessage,aid)
            assert row.availability=="revoked"
            assert (row.object_key in store.bucket.data)==(row.cleanup_status!="deleted")
        assert not (await db.get(VoiceDraft,d.draft_id)).transcript
    for ticket in tickets:
        with pytest.raises(AccessDenied):
            await proxy.read(1,ticket,(0,1))
    assert (await runner.execute(scope,authz))["state"]=="completed"
    assert (await runner.execute(scope,authz))["state"]=="completed"
    assert len(physical)==4 and physical[1]==physical[2] and len(set(physical))==3
    assert set(store.bucket.data)=={unrelated.object_key}
    async with maker() as db:
        for table in (VoiceCleanup,ChatVoiceMessage,ConversationLog,ChatGroupAttempt,VoiceDraft):
            assert not await db.scalar(select(table))
        status=await db.get(MemoryResetItem,(authz["run_id"],"phase","chat-voice"))
        assert status.state=="confirmed" and set(status.cursor["done"])=={j.id for j in jobs}
    for ticket in tickets:
        with pytest.raises(AccessDenied):
            await proxy.read(1,ticket)


@pytest.mark.asyncio
@mysql
async def test_reset_scope_cannot_expand(case,monkeypatch):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    store=case[1]
    await recording(case,"first")
    runner,scope,authz=await maintenance(case)
    await recording(case,"late")
    with pytest.raises(MemoryControlError,match="scope_changed"):
        await runner.execute(scope,authz)
    assert len(store.bucket.data)==2


async def failed_job(maker,store):
    await seed(maker)
    async with maker.begin() as db:
        r=await db.get(ChatVoiceMessage,AID)
        ref=store.reserve("assistant",b"local test")
        ref=type(ref)(AID,r.object_key,r.role,ref.sha256,ref.byte_size)
        store.upload("assistant",b"local test",reserved=ref)
        r.sha256=ref.sha256
        r.byte_size=ref.byte_size
    return ref


async def fail(maker,store):
    store.bucket.fail_delete=True
    async with maker.begin() as db:
        await revoke(db,1,AID)
        job=await db.scalar(select(VoiceCleanup))
        jid=job.id
    await clean.process(maker,jid,storage=store)
    store.bucket.fail_delete=False
    async with maker() as db:
        assert (await db.get(VoiceCleanup,jid)).status=="failed"
    return dict(environment="test",id=jid,reason="存储已恢复")


@pytest.mark.asyncio
@pytest.mark.parametrize("actor",["tech_ops","super_admin"])
async def test_authorized_retry_with_old_ticket_and_roles(monkeypatch,actor):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    store=VoiceStorage(Bucket(),"test")
    monkeypatch.setattr(VoiceStorage,"configured",lambda env:store)
    async with admin_app() as (client,maker):
        ref=await failed_job(maker,store)
        assert (await grant(client)).status_code==200
        token=await issue(client)
        assert (await read(client,token)).status_code==206
        payload=await fail(maker,store)
        assert (await read(client,token)).status_code==403
        assert (await client.get("/api/admin/chat-voice/sources/1/2",headers=auth())).status_code==404
        for role in ("observer","ai_trainer","ops_admin"):
            assert (await client.get(URL,headers=auth(role))).status_code==403
            assert (await client.post(URL+"/retry",headers=auth(role),json=payload)).status_code==403
        for changes in ({"environment":"other"},{"id":str(uuid4())},{"reason":""},{"file":"extra"}):
            assert (await client.post(URL+"/retry",headers=auth(actor),json=payload|changes)).status_code==409
        result=await client.get(URL,headers=auth(actor))
        assert result.json()["data"]["items"][0]["retry"]
        assert ref.object_key not in result.text and AID not in result.text
        other=store.upload("user",b"outside")
        for _ in range(2):
            assert (await client.post(URL+"/retry",headers=auth(actor),json=payload)).json()["data"]["result"]=="deleted"
        assert (await read(client,token)).status_code==403 and set(store.bucket.data)=={other.object_key}
        async with maker() as db:
            assert (await db.get(VoiceCleanup,payload["id"])).attempts==2
            assert (await db.get(ChatVoiceMessage,UID)).availability=="available"
            logs=list(await db.scalars(select(AdminOperationLog.target_description)))
            assert any(payload["id"] in s and "存储已恢复" in s and "deleted" in s for s in logs)
            assert not any(ref.object_key in s or token in s for s in logs)


@pytest.mark.asyncio
@pytest.mark.parametrize("event",["revoked","mismatch","active","unknown","shared","in_flight"])
async def test_retry_requires_unchanged_authority_and_references(monkeypatch,event):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    store=VoiceStorage(Bucket(),"test")
    monkeypatch.setattr(VoiceStorage,"configured",lambda env:store)
    async with admin_app() as (client,maker):
        ref=await failed_job(maker,store)
        payload=await fail(maker,store)
        async with maker.begin() as db:
            row=await db.get(ChatVoiceMessage,AID)
            job=await db.get(VoiceCleanup,payload["id"])
            if event=="revoked":
                job.invalidated=True
            if event=="active":
                row.availability,row.cleanup_status="available","none"
            if event=="mismatch":
                job.owner=2
            if event=="unknown":
                job.authority=b"x"*32
            if event=="in_flight":
                a=await db.get(ChatGroupAttempt,GID)
                a.delivery={"synthesis":{"assets":{"1":dict(asdict(ref),state="unbound")}}}
            if event=="shared":
                now=datetime.utcnow()
                db.add(VoiceDraft(draft_id=str(uuid4()),user_id=2,environment="test",terminal="wechat",
                    asr_ref="demo",config_version=1,request_id=b"shadow",asr_revision=b"a"*32,state="ready",
                    samples=10,created_at=now,expires_at=now,ticket_expires_at=now,object_key=ref.object_key))
        assert (await client.post(URL+"/retry",json=payload,headers=auth())).status_code==409
        assert ref.object_key in store.bucket.data


@pytest.mark.asyncio
async def test_orphan_commit_evidence_and_repeat(monkeypatch):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    store=VoiceStorage(Bucket(),"test")
    async with admin_app() as (_,maker):
        await seed(maker)
        ref=store.upload("assistant",b"late")
        async with maker.begin() as db:
            a=await db.get(ChatGroupAttempt,GID)
            gen=await db.get(clean.Gen,GID)
            gen.terminal_at=datetime.utcnow()-timedelta(minutes=3)
            a.delivery={**a.delivery,"synthesis":{"assets":{"1":dict(asdict(ref),state="cleanup_pending")}}}
            gen.phase="commit_unknown"
            with pytest.raises(clean.Unconfirmed):
                await clean.queue_assets(db,a,gen)
            assert ref.object_key in store.bucket.data
            gen.phase="terminal"
        for _ in range(2):
            await clean.sweep(maker,storage=store)
        assert not store.bucket.data
        async with maker() as db:
            assert not (await db.get(ChatGroupAttempt,GID)).delivery["synthesis"]["assets"]
            assert (await db.scalar(select(VoiceCleanup))).attempts==1
