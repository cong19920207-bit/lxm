"""N50/C16/N97/N98。只在隔离数据和内存对象桶验证原授权范围。"""
from dataclasses import asdict
from datetime import datetime,timedelta
import os
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.database import Base
from backend.models import ChatGroupAttempt, ChatVoiceMessage, VoiceDraft, VoiceCleanup, ConversationLog
from backend.models.admin_operation_log import AdminOperationLog
from backend.models.memory_control import MemoryRuntimeFence
from backend.models.memory_backfill import MemoryResetItem
from backend.models.visitor import VisitorChatFact
from backend.services.memory_reset_policy import POLICIES, INDEPENDENT_TABLES, ORDER
from backend.services import chat_voice_cleanup as clean
from backend.services.chat_voice_storage import revoke, VoiceStorage, VoiceAccess, AccessDenied
from backend.services.memory_reset_service import MemoryResetService,REQUIRED_SEALS,MemoryControlError,digest
from tests.chat_ops_support import seed,AID,UID,GID
from tests.chat_voice_admin_support import admin_app
from tests.test_chat_voice_storage import Bucket,bind
from tests.chat_voice_support import isolated_db,migrate
from tests.test_chat_voice_admission import case,recording
from tests.test_chat_voice_projection import build,cap,published,credentials,mysql
from tests.test_chat_voice_access import auth,grant,issue,read

URL="/api/admin/chat-voice/cleanup"


@pytest.mark.asyncio
@mysql
async def test_m10_empty_roundtrip_and_block_nonempty_downgrade(case,monkeypatch):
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


async def maintenance(maker, *, keep_old_vectors=False):
    async with maker.begin() as db:
        db.add(MemoryRuntimeFence(environment_id="isolated:voice",target_epoch=1,
            target_fingerprint=b"x"*32,mode="active"))
    seals = REQUIRED_SEALS
    resources = []
    if keep_old_vectors:
        from backend.services.memory_production_release import (
            ProductionResetService, PRODUCTION_SEALS, ReadOnlyVectorTransition,
        )
        seals = PRODUCTION_SEALS
        old = {"cluster_fingerprint": "a"*64, "collection": "old", "partition": "default"}
        new = {**old, "collection": "new"}
        adapters = {}
        for target, other, policy, count in ((old, new, "preserve", 3), (new, old, "require_empty", 0)):
            key = "vector-" + target["collection"]
            resources.append({"key": key+":default", "adapter": key, "target": target})
            adapters[key] = ReadOnlyVectorTransition(target, other, policy=policy,
                count=AsyncMock(return_value=count), partitions=AsyncMock(return_value=["default"]))
        runner = ProductionResetService(maker, "isolated:voice", b"x"*32, adapters=adapters)
    else:
        runner = MemoryResetService(maker, "isolated:voice", b"x"*32)
    scope=await runner.preview(resources=resources)
    authorization=dict(run_id=str(uuid4()),operator_id=1,environment_id="isolated:voice",
        manifest_hash=scope["manifest_hash"],seals={k:"a"*64 for k in seals})
    return runner,scope,authorization


def test_reviewed_tables_preserve_only_and_full_schema_is_explicit():
    assert len(POLICIES) == len(ORDER) == 160
    assert set(POLICIES) == set(ORDER) == set(Base.metadata.tables)
    # This assertion is independent of the production list. No runtime prefix match.
    reviewed = {name for name in Base.metadata.tables
                if name.startswith(("bgm_", "feed_image_", "feed_video_", "h5_", "pet_", "star_"))}
    reviewed.update({"entry_copy_group", "feed_pin", "feed_pin_order", "feed_publication"})
    assert len(reviewed) == 89 and reviewed == INDEPENDENT_TABLES
    for name in reviewed:
        assert POLICIES[name] == {"action": "preserve", "changed": ()}
        assert all(fk.column.table.name in reviewed | {"users", "feed_post"}
                   for fk in Base.metadata.tables[name].foreign_keys)


@pytest.mark.asyncio
async def test_s15_independent_data_is_read_only_and_checked_again_before_open(monkeypatch):
    from backend.models import User
    from backend.models.bgm import BgmCatalog
    from backend.models.entry_copy import EntryCopyGroup
    from backend.models.feed_video import FeedPinOrder
    from backend.models.pet_health import PetJobHealth
    from backend.models.daily_star_private import StarWish
    from backend.models.visitor import VisitorCoverage

    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    monkeypatch.setenv("CHAT_VOICE_ENV", "test")
    async with isolated_db() as engine:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        now = datetime(2026, 12, 20)
        async with maker.begin() as db:
            db.add(User(id=1, username="isolated", password_hash="synthetic"))
            await db.flush()
            db.add_all([
                BgmCatalog(id=1, catalog_version=7), FeedPinOrder(id=1, version=3),
                EntryCopyGroup(first_text="早上好", second_text="今天见"),
                PetJobHealth(producer="test-only", last_run_at=now, summary={"count": 3}),
                StarWish(user_id=1, request_id="private-test", body="保留的心愿"),
                *(VisitorCoverage(source=s, starts_at=now, ends_at=now+timedelta(hours=1),
                                  evidence="测试") for s in ("chat.success", "chat.starts")),
            ])
        runner, scope, authz = await maintenance(maker)
        run_id = await runner._start(scope, authz)
        await runner._baseline(run_id, scope)
        # A changed non-key column with an unchanged row count must stop the run.
        async with maker.begin() as db:
            (await db.get(BgmCatalog, 1)).catalog_version = 8
        with pytest.raises(MemoryControlError, match="preserved_values_changed"):
            await runner.execute(scope, authz)
        async with maker.begin() as db:
            assert (await db.get(MemoryRuntimeFence, "isolated:voice")).mode == "maintenance"
            (await db.get(BgmCatalog, 1)).catalog_version = 7
        assert (await runner.execute(scope, authz))["state"] == "completed"
        async with maker.begin() as db:
            data = {}
            for name in INDEPENDENT_TABLES:
                item = await db.get(MemoryResetItem, (run_id, "resource", "sql:"+name))
                assert item.state == "confirmed" and set(item.fixed_scope) == {"table", "columns"}
                table = runner._metadata.tables[name]
                rows = (await db.execute(select(table).order_by(*table.primary_key))).mappings().all()
                assert item.before_count == item.after_count == len(rows)
                assert item.preserve_digest_before == item.preserve_digest_after == item.result_digest == digest(rows)
                if rows:
                    data[name] = len(rows)
            assert data == {"bgm_catalog": 1, "feed_pin_order": 1, "entry_copy_group": 1,
                            "pet_job_health": 1, "star_wish": 1, "h5_visitor_coverage": 2}
            assert await db.scalar(select(StarWish.body)) == "保留的心愿"
            (await db.get(PetJobHealth, "test-only")).summary = {"count": 4}
        with pytest.raises(MemoryControlError, match="post_t0_write_detected"):
            await runner.open(run_id, authz)
        async with maker() as db:
            assert (await db.get(MemoryRuntimeFence, "isolated:voice")).mode == "maintenance"


@pytest.mark.asyncio
@mysql
async def test_h5_full_schema_still_blocks_unauthorized_table(case,monkeypatch,cap):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    await build(case,cap,monkeypatch,input_kind="voice",output_kind="voice")
    with monkeypatch.context() as patch:
        patch.delitem(POLICIES, "h5_visitor_chat_fact")
        with pytest.raises(MemoryControlError,match="schema_table_not_allowlisted"):
            await maintenance(case[0])
    runner = MemoryResetService(case[0], "isolated:voice", b"x"*32)
    async with case[0].begin() as db:
        await db.execute(text("ALTER TABLE h5_visitor_chat_fact ADD COLUMN unreviewed TEXT"))
    with pytest.raises(MemoryControlError, match="schema_columns_not_allowlisted"):
        await runner.preview(resources=[])
    async with case[0]() as db:
        assert list(await db.scalars(select(ChatVoiceMessage.availability)))==["available","available"]
    assert len(case[1].bucket.data) == 2


@pytest.mark.asyncio
@mysql
@pytest.mark.parametrize("keep_old_vectors", [False, True], ids=["maintenance", "release-policy"])
async def test_h5_full_reset_keeps_statistics_until_normal_expiry(case, monkeypatch, cap, keep_old_vectors):
    from backend.schemas.chat import ChatVisitorReference
    from backend.services.analytics_chat import chat_report
    from backend.services.analytics_visits import VisitFacts
    from backend.services.analytics_coverage import record_coverage
    from backend.services.visitor_events import beijing_day
    from backend.services.visitor_reports import clean as expire
    from backend.models.visitor import VisitorActivation, VisitorDevice, VisitorEvent
    from backend.models import VoiceUsage

    monkeypatch.setenv("CHAT_VOICE_ENV", "test")
    maker, store, _ = case
    ref = ChatVisitorReference(visitor_id=uuid4(), event_id=uuid4())
    await build(case, cap, monkeypatch, input_kind="voice", output_kind="voice", visitor_reference=ref)
    async with maker.begin() as db:
        fact = (await db.scalars(select(VisitorChatFact))).one()
        assert fact.round_id and fact.visitor_id == str(ref.visitor_id) and fact.event_id == str(ref.event_id)
        assert (await db.get(ConversationLog, fact.conversation_id)).role == "user"
        at = fact.accepted_at
        day = beijing_day(at)
        db.add(VisitorActivation(id=1, enabled_at=at-timedelta(hours=1)))
        db.add(VisitorDevice(visitor_id=fact.visitor_id, first_at=at, last_at=at, identity="1",
                             last_event_id=fact.event_id, network={"region": "测试"}))
        db.add(VisitorEvent(event_id=fact.event_id, visitor_id=fact.visitor_id, visit_id=str(uuid4()),
                            day=day, kind="action", action="chat_speech", entry="main/chat",
                            occurred_at=at, received_at=at, identity="1", identity_source="token"))
        await db.flush()
        for source in ("chat.starts", "chat.success", "visit.attribution"):
            await db.run_sync(record_coverage, source, at-timedelta(hours=1), at+timedelta(hours=1), "local-test")
        assert await db.scalar(select(VoiceUsage))

    def report(session):
        result = chat_report(VisitFacts(session, day, day, at+timedelta(seconds=1)))
        return [result[key]["value"] for key in ("started", "first", "three")]

    async with maker() as db:
        assert await db.run_sync(report) == [1, 1, 0]
    runner, scope, authz = await maintenance(maker, keep_old_vectors=keep_old_vectors)
    assert not scope["absent_planned_tables"] and len(scope["schema"]) == 160
    assert ("production_policy" in scope) == keep_old_vectors
    assert len(scope["chat_voice"]["objects"]) == len(store.bucket.data) == 2
    assert (await runner.execute(scope, authz))["state"] == "completed"
    assert (await runner.open(authz["run_id"], authz))["state"] == "opened"
    assert not store.bucket.data
    async with maker.begin() as db:
        for model in (VoiceCleanup, ChatVoiceMessage, ConversationLog, ChatGroupAttempt, VoiceDraft):
            assert not await db.scalar(select(model))
        assert await db.scalar(select(VoiceUsage))
        assert await db.run_sync(report) == [1, 1, 0]
        await db.run_sync(expire, at+timedelta(days=30, microseconds=-1))
        assert await db.scalar(select(VisitorChatFact))
        await db.run_sync(expire, at+timedelta(days=30))
        assert not await db.scalar(select(VisitorChatFact))
        assert not await db.scalar(select(VisitorEvent))
        assert (await db.get(VisitorDevice, str(ref.visitor_id))).network is None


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
    runner,scope,authz=await maintenance(maker)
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
    runner,scope,authz=await maintenance(case[0])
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
