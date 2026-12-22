"""STEP015 real independent MySQL/Redis fault evidence; no live model calls."""
import asyncio
from dataclasses import replace
from datetime import datetime,timedelta
import os
from types import SimpleNamespace
import uuid
import pytest
from sqlalchemy import select,func,text
from tests.test_memory_config_mysql import mysql_sessions
from backend.models.user import User
from backend.models.relationship import Relationship
from backend.models.agent_message import AgentMessage
from backend.models.future_consumption import FutureConsumption
from backend.models.chat_lifecycle import ChatLifecycleEffect
from backend.services import future_lifecycle as life
pytestmark=[pytest.mark.asyncio,pytest.mark.skipif(os.getenv('RUN_M3_MYSQL_TESTS')!='1',reason='isolated MySQL opt in')]

import pytest_asyncio

@pytest_asyncio.fixture(autouse=True)
async def active_fence(mysql_sessions,monkeypatch):
    from backend.models.memory_control import MemoryRuntimeFence
    from backend.services.memory_business_guard import business_epoch
    env='isolated:future-fault-'+uuid.uuid4().hex[:10];fingerprint=b'z'*32
    async with mysql_sessions() as db:
        db.add(MemoryRuntimeFence(environment_id=env,target_epoch=1,target_fingerprint=fingerprint,mode='active'))
        await db.commit()
    monkeypatch.setenv('MEMORY_RUNTIME_ENVIRONMENT_ID',env)
    token=business_epoch.set(dict(environment_id=env,target_epoch=1,target_fingerprint=fingerprint.hex()))
    try:yield
    finally:business_epoch.reset(token)

async def seed(sessions):
    async with sessions() as db:
        user=User(username=uuid.uuid4().hex[:20],password_hash='test');db.add(user);await db.flush()
        rel=Relationship(user_id=user.id,level=2,growth_value=800,future_timestamp=__import__("time").time().__int__(),future_action='原预约',future_slot_version=3,proactive_times=0)
        db.add(rel);await db.commit();return life.Slot.from_row(rel)

async def setup(sessions):
    slot=await seed(sessions);h=await life.accept(slot,sessions=sessions);return slot,h

async def success(h,sessions,kind='normal',**kw):
    return await life.commit_success(h,str(uuid.uuid4()),content='内容' if kind=='normal' else '突然想起一件事想跟你说~',
        score=8,success_kind=kind,round_id=str(uuid.uuid4()),sessions=sessions,**kw)

async def deadline(sessions,h,seconds):
    async with sessions() as db:
        row=await db.get(FutureConsumption,h.consume_id)
        row.deadline_at=await life.db_now(db)+timedelta(seconds=seconds);row.accepted_at=row.deadline_at-timedelta(seconds=180)
        row.reconcile_until=row.deadline_at+timedelta(seconds=60);row.lease_until=row.deadline_at
        await db.commit();return replace(h,deadline_at=row.deadline_at,reconcile_until=row.reconcile_until)

async def test_repeat_identity_fixed_deadline_and_single_owner(mysql_sessions):
    slot=await seed(mysql_sessions)
    a,b=await asyncio.gather(life.accept(slot,sessions=mysql_sessions),life.accept(slot,sessions=mysql_sessions))
    assert sorted([type(a).__name__,type(b).__name__])==['Execution','Result']
    h=a if isinstance(a,life.Execution) else b
    async with mysql_sessions() as db:
        row=await db.get(FutureConsumption,h.consume_id)
        assert row.deadline_at-row.accepted_at==timedelta(seconds=180)
    repeated=await life.accept(slot,sessions=mysql_sessions)
    assert repeated.consume_id==h.consume_id and repeated.terminal=='pending'
    assert await life.renew(h,sessions=mysql_sessions)
    async with mysql_sessions() as db:assert (await db.get(FutureConsumption,h.consume_id)).deadline_at==h.deadline_at

@pytest.mark.parametrize('kind',['normal','fallback'])
async def test_success_effect_inventory_and_late_failure_cannot_reverse(mysql_sessions,kind):
    slot,h=await setup(mysql_sessions);r=await success(h,mysql_sessions,kind)
    assert r.terminal=='success' and r.commit_evidence=='atomic_decision'
    assert set(r.effects)==({'step6','normal_decay','handler_proactive','agent_count'} if kind=='normal' else {'handler_proactive','agent_count'})
    assert (await life.fail(h,'deadline_exceeded',sessions=mysql_sessions)).terminal=='success'
    async with mysql_sessions() as db:assert await db.scalar(select(func.count()).select_from(AgentMessage))==1

@pytest.mark.parametrize('kind',['normal','fallback'])
@pytest.mark.parametrize('offset',[0,-.001])
async def test_no_success_at_or_after_deadline(mysql_sessions,kind,offset):
    slot,h=await setup(mysql_sessions);h=await deadline(mysql_sessions,h,offset)
    with pytest.raises(life.LostOwnership):await success(h,mysql_sessions,kind)
    assert (await life.reconcile(h.user_id,h.consume_id,sessions=mysql_sessions)).terminal=='failed'
    async with mysql_sessions() as db:
        assert await db.scalar(select(func.count()).select_from(AgentMessage))==0
        assert await db.scalar(select(func.count()).select_from(ChatLifecycleEffect))==0

@pytest.mark.parametrize('kind',['normal','fallback'])
async def test_fresh_update_clock_blocks_crossing_after_precheck(mysql_sessions,kind):
    slot,h=await setup(mysql_sessions);h=await deadline(mysql_sessions,h,.35)
    async def delay(db):await db.execute(text('SELECT SLEEP(0.40)'))
    with pytest.raises(life.LostOwnership):await success(h,mysql_sessions,kind,before_cas=delay)
    async with mysql_sessions() as db:assert await db.scalar(select(func.count()).select_from(AgentMessage))==0

@pytest.mark.parametrize('kind',['normal','fallback'])
async def test_commit_ack_after_D_and_lost_ack_preserve_original_success(mysql_sessions,kind):
    from sqlalchemy.ext.asyncio import AsyncSession,async_sessionmaker
    slot,h=await setup(mysql_sessions);h=await deadline(mysql_sessions,h,.4)
    class LostAck(AsyncSession):
        async def commit(self):
            prepared=any(isinstance(x,FutureConsumption) and x.phase=='commit_prepared' for x in self.dirty)
            await super().commit()
            if not prepared:raise ConnectionError('injected ACK loss')
    broken=async_sessionmaker(mysql_sessions.kw['bind'],class_=LostAck,expire_on_commit=False)
    notices=[]
    async def delay(db):await db.execute(text('SELECT SLEEP(0.5)'))
    result=await success(h,broken,kind,after_cas=delay,on_success=lambda:notices.append('confirmed'))
    assert result.terminal=='success' and notices==['confirmed']
    async with mysql_sessions() as db:
        row=await db.get(FutureConsumption,h.consume_id)
        assert row.decision_at<row.deadline_at<datetime.utcnow()

@pytest.mark.parametrize('kind',['normal','fallback'])
async def test_owner_loss_and_new_slot_block_old_save(mysql_sessions,kind):
    slot,h=await setup(mysql_sessions)
    async with mysql_sessions() as db:
        row=await db.get(FutureConsumption,h.consume_id);row.lease_epoch+=1;await db.commit()
    with pytest.raises(life.LostOwnership):await success(h,mysql_sessions,kind)
    # The old identity can never clear a same-value rewrite (ABA).
    async with mysql_sessions() as db:
        rel=await db.scalar(select(Relationship).where(Relationship.user_id==slot.user_id));rel.future_slot_version+=1;await db.commit()
    assert not await life.clear_slot(slot,sessions=mysql_sessions)
    async with mysql_sessions() as db:assert (await db.scalar(select(Relationship))).future_action=='原预约'

async def test_redis_atomic_counts_frozen_success_day_and_sql_effects(mysql_sessions,monkeypatch):
    from redis.asyncio import Redis
    from backend.services import step8_subchain as step8
    slot,h=await setup(mysql_sessions);await success(h,mysql_sessions)
    monkeypatch.setattr(life,'async_session_maker',mysql_sessions)
    output=SimpleNamespace(future=SimpleNamespace(time_natural='明天',action='新预约'))
    monkeypatch.setattr(step8.random,'random',lambda:0)
    monkeypatch.setattr(step8,'parse_future_time',lambda value:slot.timestamp+3600)
    await asyncio.gather(*(step8._decay_gate_and_update(h,output) for _ in range(3)))
    prefix='lxm015:'+uuid.uuid4().hex+':'
    redis=Redis(host='127.0.0.1',port=6379,decode_responses=True)
    try:
        old_day=(datetime.utcnow()-timedelta(days=1)).date()
        async with mysql_sessions() as db:
            effect=await life.effect_row(db,h.user_id,h.consume_id,'agent_count');effect.effect_date=old_day;await db.commit()
        await asyncio.gather(*(life.handler_effects(h.user_id,h.consume_id,sessions=mysql_sessions,redis=redis,key_prefix=prefix) for _ in range(5)))
        assert await redis.get(f'{prefix}agent:count:{h.user_id}:{old_day:%Y-%m-%d}')=='1'
        assert await redis.get(f'{prefix}agent:count:{h.user_id}:{datetime.utcnow():%Y-%m-%d}') is None
        assert await redis.ttl(f'{prefix}agent:future:effect:{h.consume_id}')>=life.TIMING.retention_seconds
        async with mysql_sessions() as db:
            rel=await db.scalar(select(Relationship));assert rel.proactive_times==2
            assert rel.future_action=='新预约' and rel.future_slot_version==slot.version+1
    finally:
        keys=await redis.keys(prefix+'*')
        if keys:await redis.delete(*keys)
        await redis.aclose()

async def test_unknown_lock_read_does_not_clear_or_repeat(mysql_sessions):
    slot,h=await setup(mysql_sessions)
    await life.prepare(h,str(uuid.uuid4()),sessions=mysql_sessions)
    async with mysql_sessions() as blocker:
        await life.lock_user(blocker,h.user_id)
        assert (await life.reconcile(h.user_id,h.consume_id,sessions=mysql_sessions)).terminal=='unverified'
        # An explicit captured-slot cleanup cannot bypass an unresolved consumption.
        await blocker.rollback()
    assert not await life.clear_slot(slot,sessions=mysql_sessions)
    repeated=await life.accept(slot,sessions=mysql_sessions)
    assert repeated.consume_id==h.consume_id and repeated.terminal=='unverified'

@pytest.mark.parametrize('kind',['normal','fallback'])
async def test_independent_lock_wait_crosses_D(mysql_sessions,kind):
    slot,h=await setup(mysql_sessions);h=await deadline(mysql_sessions,h,.35)
    async with mysql_sessions() as blocker:
        await life.lock_user(blocker,h.user_id)
        task=asyncio.create_task(success(h,mysql_sessions,kind))
        await asyncio.sleep(.45);await blocker.rollback()
        with pytest.raises(life.LostOwnership):await task
    assert (await life.reconcile(h.user_id,h.consume_id,sessions=mysql_sessions)).terminal=='failed'
    async with mysql_sessions() as db:assert await db.scalar(select(func.count()).select_from(AgentMessage))==0


async def test_s15_preserves_success_anchor_but_excludes_cleared_result(mysql_sessions):
    from backend.models.memory_backfill import MemoryResetRun,MemoryResetItem
    from backend.services.memory_reset_policy import updates,unsettled
    slot,h=await setup(mysql_sessions);await success(h,mysql_sessions,'fallback')
    run_id=str(uuid.uuid4());now=datetime.utcnow()
    async with mysql_sessions() as db:
        row=await db.get(FutureConsumption,h.consume_id)
        assert not unsettled('future_consumption',dict(state='success',phase='terminal'))
        assert not unsettled('chat_generation',dict(state='success',phase='terminal'))
        assert unsettled('future_consumption',dict(state='pending',phase='commit_unknown'))
        run=MemoryResetRun(run_id=run_id,environment_id='isolated:test015',manifest_hash=b'm'*32,
            protocol_version='s15-v1',target_epoch=2,target_fingerprint=b'f'*32,t0=now,phase='sql',state='running',operator_id=1)
        db.add(run);await db.flush()
        db.add(MemoryResetItem(run_id=run_id,kind='resource',resource_key='sql:future_consumption',state='confirmed',
            fixed_scope={'ids':[{'consume_id':h.consume_id}]},cursor={'index':1}))
        before=(row.state,row.commit_marker,row.decision_at,row.deadline_at,row.success_kind)
        for k,v in updates('future_consumption',{c.name:getattr(row,c.name) for c in row.__table__.columns},run).items():setattr(row,k,v)
        rel=await db.scalar(select(Relationship));rel.future_action=None;rel.future_timestamp=None;rel.future_slot_version+=1
        await db.commit()
        assert (row.state,row.commit_marker,row.decision_at,row.deadline_at,row.success_kind)==before
        assert row.agent_message_id is None and row.slot_action==''
    result=await life.reconcile(h.user_id,h.consume_id,sessions=mysql_sessions)
    assert result.terminal=='cleared' and result.agent_message_id is None
    called=[]
    async def bad(*args):called.append(1)
    assert not await life.sql_effect(h.user_id,h.consume_id,'handler_proactive',bad,sessions=mysql_sessions)
    assert not called

async def test_blacklist_or_expired_cleanup_never_clears_unknown_consumption(mysql_sessions):
    slot,h=await setup(mysql_sessions);await life.prepare(h,str(uuid.uuid4()),sessions=mysql_sessions)
    assert not await life.clear_slot(slot,sessions=mysql_sessions)
    # A duplicate current read between prepare and original save cannot fail the live worker.
    assert (await life.reconcile(h.user_id,h.consume_id,sessions=mysql_sessions)).terminal=='unverified'
    async with mysql_sessions() as db:assert (await db.get(FutureConsumption,h.consume_id)).state=='pending'

async def test_original_step6_writers_advance_version_on_same_value_rewrite(mysql_sessions,monkeypatch):
    from backend.services.relationship_service import RelationshipService
    from backend.services import relationship_service
    slot,h=await setup(mysql_sessions)
    monkeypatch.setattr(relationship_service,'parse_future_time',lambda value:slot.timestamp)
    async with mysql_sessions() as db:
        rel=await db.scalar(select(Relationship));svc=RelationshipService(db)
        output=SimpleNamespace(**{key:'无' for key in svc._STEP6_FIELD_MAP})
        await svc.update_relationship_from_step6(rel,output,future_time_natural='原时间',future_action=slot.action)
        await db.commit();await db.refresh(rel)
        assert rel.future_slot_version==slot.version+1
    assert not await life.clear_slot(slot,sessions=mysql_sessions)
    async with mysql_sessions() as db:
        rel=await db.scalar(select(Relationship));svc=RelationshipService(db)
        await svc.update_relationship_from_step6(rel,output,future_action='无')
        await db.commit();await db.refresh(rel)
        assert rel.future_slot_version==slot.version+2 and rel.future_action is None
        monkeypatch.setattr(relationship_service,'parse_future_time',lambda value:None)
        await svc.update_relationship_from_step6(rel,output,future_time_natural='坏时间',future_action='预约')
        await db.commit();await db.refresh(rel)
        assert rel.future_slot_version==slot.version+3 and rel.future_action is None

async def test_lost_snapshot_records_unknown_without_regeneration_and_recovers_counter(mysql_sessions,monkeypatch):
    from unittest.mock import AsyncMock
    import backend.redis_client
    slot,h=await setup(mysql_sessions);await success(h,mysql_sessions,'normal')
    redis=AsyncMock();monkeypatch.setattr(backend.redis_client,'get_redis',AsyncMock(return_value=redis))
    async with mysql_sessions() as db:
        for effect in (await db.scalars(select(ChatLifecycleEffect))).all():effect.lease_until=datetime.utcnow()-timedelta(seconds=1)
        await db.commit()
    await life.recover_effects(h.user_id,h.consume_id,sessions=mysql_sessions)
    await life.recover_effects(h.user_id,h.consume_id,sessions=mysql_sessions)
    async with mysql_sessions() as db:
        effects=dict((await db.execute(select(ChatLifecycleEffect.effect_kind,ChatLifecycleEffect.state))).all())
        assert effects=={'normal_decay':'unverified','step6':'unverified','handler_proactive':'done','agent_count':'done'}
        assert (await db.scalar(select(Relationship))).proactive_times==1
        assert await db.scalar(select(func.count()).select_from(AgentMessage))==1
    redis.eval.assert_awaited_once()


@pytest.mark.parametrize("reason", ["step6_no_result", "step6_llm_timeout"])
async def test_step6_failure_cannot_complete_or_undo_delivery(mysql_sessions, monkeypatch, reason):
    from unittest.mock import AsyncMock
    from backend.services import memory_llm_service, step6_orchestrator as step6

    _, handle = await setup(mysql_sessions)
    await success(handle, mysql_sessions)
    monkeypatch.setattr(memory_llm_service, "get_memory_writer", AsyncMock(return_value=object()))
    monkeypatch.setattr(step6, "build_step6_prompt", AsyncMock(return_value="fixture"))
    monkeypatch.setattr(step6, "_RETRY_BACKOFF_SEC", 0)
    model = AsyncMock(side_effect=TimeoutError())
    monkeypatch.setattr(step6.llm_client, "chat_sync", model)

    async def exhausted():
        if reason == "step6_no_result":
            return None
        snapshot = step6.Step6Snapshot(handle.user_id, str(uuid.uuid4()), [], "输入", "人格", "朋友")
        return await step6.execute_step6(snapshot, raise_on_failure=True)

    await life.step6_effect(handle, exhausted, sessions=mysql_sessions)
    async with mysql_sessions() as db:
        effect = await life.effect_row(db, handle.user_id, handle.consume_id, "step6")
        assert (effect.state, effect.last_reason, effect.completed_at) == ("failed", reason, None)
        assert model.await_count == (2 if reason == "step6_llm_timeout" else 0)
        assert (await db.get(FutureConsumption, handle.consume_id)).state == "success"
        assert await db.scalar(select(func.count()).select_from(AgentMessage)) == 1


@pytest.mark.parametrize("worker_lost", [False, True], ids=["slow-owner", "lost-owner"])
async def test_running_step6_recovery_requires_owner_loss(mysql_sessions, monkeypatch, worker_lost):
    from backend.services import future_handler

    monkeypatch.setattr(future_handler, "async_session_maker", mysql_sessions)
    monkeypatch.setattr(life, "async_session_maker", mysql_sessions)
    slot, handle = await setup(mysql_sessions)
    await success(handle, mysql_sessions)
    async with mysql_sessions() as db:
        # All other post-delivery effects have finished, as in the reported cases.
        for effect in await db.scalars(select(ChatLifecycleEffect).where(ChatLifecycleEffect.effect_kind != "step6")):
            effect.state = "done"
        await db.commit()

    entered, release = asyncio.Event(), asyncio.Event()
    extractions = []
    async def extract():
        extractions.append(handle.consume_id)
        entered.set()
        await release.wait()
        return {"counts": {}, "items": []}

    # A scanner in a different process has no entry in its local snapshot set.
    task = asyncio.create_task(life.step6_effect(handle, extract))
    scanner = future_handler.FutureSlotHandler()
    try:
        await asyncio.wait_for(entered.wait(), 5)
        if worker_lost:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        await scanner._reconcile_pending()
        async with mysql_sessions() as db:
            effect = await life.effect_row(db, handle.user_id, handle.consume_id, "step6")
            assert effect.state == "running"  # The original protection period is still valid.
            effect.lease_until = await life.db_now(db) - timedelta(seconds=1)
            await db.commit()
        await asyncio.gather(scanner._reconcile_pending(), life.recover_effects(handle.user_id, handle.consume_id))
        async with mysql_sessions() as db:
            effect = await life.effect_row(db, handle.user_id, handle.consume_id, "step6")
            assert effect.state == ("unverified" if worker_lost else "running")
            assert effect.last_reason == ("execution_lost" if worker_lost else None)
            assert effect.completed_at is None
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)

    await scanner._reconcile_pending()
    await life.step6_effect(handle, extract)
    repeated = await life.accept(slot)
    assert repeated.terminal == "success" and repeated.success_kind == "normal"
    assert extractions == [handle.consume_id]
    async with mysql_sessions() as db:
        effect = await life.effect_row(db, handle.user_id, handle.consume_id, "step6")
        assert effect.state == ("unverified" if worker_lost else "done")
        assert effect.attempts == 1
        assert await db.scalar(select(func.count()).select_from(AgentMessage)) == 1


async def test_scanner_discovers_orphan_when_only_step6_is_running(mysql_sessions, monkeypatch):
    from backend.services import future_handler

    monkeypatch.setattr(future_handler, "async_session_maker", mysql_sessions)
    monkeypatch.setattr(life, "async_session_maker", mysql_sessions)
    _, handle = await setup(mysql_sessions)
    await success(handle, mysql_sessions)
    async def cancelled_extraction():
        raise asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await life.step6_effect(handle, cancelled_extraction)
    async with mysql_sessions() as db:
        for effect in await db.scalars(select(ChatLifecycleEffect)):
            if effect.effect_kind == "step6":
                effect.lease_until = await life.db_now(db) - timedelta(seconds=1)
            else:
                effect.state = "done"
        await db.commit()

    await future_handler.FutureSlotHandler()._reconcile_pending()
    async with mysql_sessions() as db:
        effect = await life.effect_row(db, handle.user_id, handle.consume_id, "step6")
        assert (effect.state, effect.last_reason, effect.attempts) == ("unverified", "execution_lost", 1)


async def test_slow_step6_survives_contention_on_its_lease_row(mysql_sessions, monkeypatch):
    _, handle = await setup(mysql_sessions)
    await success(handle, mysql_sessions)
    monkeypatch.setattr(life, 'TIMING', replace(life.TIMING, lease_ms=1800, renew_ms=200, probe_timeout_ms=500))
    # Force the running task to renew during the controlled lock interval.
    handle = replace(handle, reconcile_until=datetime.utcnow())
    entered, finish, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()
    async def extract():
        entered.set()
        try:
            await finish.wait()
            return {"counts": {}, "items": []}
        except asyncio.CancelledError:
            cancelled.set()
            raise

    task = asyncio.create_task(life.step6_effect(handle, extract, sessions=mysql_sessions))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        async with mysql_sessions() as holder:
            await life.effect_row(holder, handle.user_id, handle.consume_id, 'step6')
            # Contention may delay lease maintenance while the independent extraction is live.
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(cancelled.wait(), timeout=1.1)
            await holder.rollback()
    finally:
        finish.set()
        await asyncio.gather(task, return_exceptions=True)
    async with mysql_sessions() as db:
        effect = await life.effect_row(db, handle.user_id, handle.consume_id, 'step6')
        assert (effect.state, effect.attempts) == ('done', 1)


async def test_delayed_liveness_read_does_not_cancel_ongoing_extraction(mysql_sessions, monkeypatch):
    _, handle = await setup(mysql_sessions)
    await success(handle, mysql_sessions)
    monkeypatch.setattr(life, 'TIMING', replace(life.TIMING, lease_ms=1800, renew_ms=100, probe_timeout_ms=500))
    read_started, resume_read = asyncio.Event(), asyncio.Event()
    finish, cancelled = asyncio.Event(), asyncio.Event()
    original_check = life._check_step6_connection

    async def delayed_read(db, lock_name):
        read_started.set()
        await resume_read.wait()
        return await original_check(db, lock_name)

    async def extract():
        try:
            await finish.wait()
            return {"counts": {}, "items": []}
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr(life, '_check_step6_connection', delayed_read)
    task = asyncio.create_task(life.step6_effect(handle, extract, sessions=mysql_sessions))
    try:
        await asyncio.wait_for(read_started.wait(), 5)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(cancelled.wait(), timeout=0.85)
    finally:
        finish.set()
        resume_read.set()
        await asyncio.gather(task, return_exceptions=True)
    async with mysql_sessions() as db:
        effect = await life.effect_row(db, handle.user_id, handle.consume_id, 'step6')
        assert (effect.state, effect.attempts) == ('done', 1)


async def test_legacy_running_step6_requires_retirement_of_that_owner(mysql_sessions, monkeypatch):
    from backend.services import future_handler

    monkeypatch.setattr(future_handler, "async_session_maker", mysql_sessions)
    monkeypatch.setattr(life, "async_session_maker", mysql_sessions)
    _, handle = await setup(mysql_sessions)
    await success(handle, mysql_sessions)
    async with mysql_sessions() as db:
        for effect in await db.scalars(select(ChatLifecycleEffect)):
            if effect.effect_kind == "step6":
                # Persisted by the earlier binary: only the parent worker UUID is present.
                assert effect.lease_owner == handle.owner
                effect.state, effect.attempts = "running", 1
                effect.lease_until = await life.db_now(db) - timedelta(seconds=1)
            else:
                effect.state = "done"
        await db.commit()
    await future_handler.FutureSlotHandler()._reconcile_pending()
    await life.recover_effects(handle.user_id, handle.consume_id, running_step6_only=True,
                               retired_step6_owner=str(uuid.uuid4()))
    async with mysql_sessions() as db:
        assert (await life.effect_row(db, handle.user_id, handle.consume_id, "step6")).state == "running"
    await life.recover_effects(handle.user_id, handle.consume_id, running_step6_only=True,
                               retired_step6_owner=handle.owner)
    async with mysql_sessions() as db:
        effect = await life.effect_row(db, handle.user_id, handle.consume_id, "step6")
        assert (effect.state, effect.last_reason, effect.attempts) == ("unverified", "execution_lost", 1)


async def test_step6_terminal_write_timeout_is_not_a_second_extraction(mysql_sessions, monkeypatch):
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    from backend.services import future_handler

    class ShortLockWait(AsyncSession):
        async def __aenter__(self):
            await super().__aenter__()
            await self.execute(text('SET SESSION innodb_lock_wait_timeout=1'))
            return self

    worker = async_sessionmaker(mysql_sessions.kw['bind'], class_=ShortLockWait, expire_on_commit=False)
    monkeypatch.setattr(life, 'async_session_maker', mysql_sessions)
    monkeypatch.setattr(future_handler, 'async_session_maker', mysql_sessions)
    slot, handle = await setup(mysql_sessions)
    await success(handle, mysql_sessions)
    extractions = []
    async with mysql_sessions() as blocker:
        async def extracted():
            extractions.append(handle.consume_id)
            await life.effect_row(blocker, handle.user_id, handle.consume_id, 'step6')
            return {"counts": {}, "items": []}

        with pytest.raises(OperationalError) as timeout:
            await life.step6_effect(handle, extracted, sessions=worker)
        assert timeout.value.orig.args[0] == 1205
        await blocker.rollback()
    async with mysql_sessions() as db:
        for effect in await db.scalars(select(ChatLifecycleEffect)):
            if effect.effect_kind == 'step6':
                assert effect.state == 'running'
                effect.lease_until = await life.db_now(db) - timedelta(seconds=1)
            else:
                effect.state = 'done'
        await db.commit()
    await future_handler.FutureSlotHandler()._reconcile_pending()
    await life.step6_effect(handle, extracted, sessions=worker)
    assert extractions == [handle.consume_id]
    assert (await life.accept(slot)).terminal == 'success'
    async with mysql_sessions() as db:
        effect = await life.effect_row(db, handle.user_id, handle.consume_id, 'step6')
        assert (effect.state, effect.last_reason, effect.attempts) == ('unverified', 'execution_lost', 1)
        assert effect.completed_at is None
        assert await db.scalar(select(func.count()).select_from(AgentMessage)) == 1

async def test_counter_done_cleanup_retry_preserves_new_slot_and_never_recounts(mysql_sessions,monkeypatch):
    from unittest.mock import AsyncMock
    slot,h=await setup(mysql_sessions);await success(h,mysql_sessions,'fallback')
    redis=AsyncMock();original=life.clear_slot
    monkeypatch.setattr(life,'clear_slot',AsyncMock(side_effect=ConnectionError('cleanup unavailable')))
    with pytest.raises(ConnectionError):await life.handler_effects(h.user_id,h.consume_id,sessions=mysql_sessions,redis=redis)
    monkeypatch.setattr(life,'clear_slot',original)
    await life.handler_effects(h.user_id,h.consume_id,sessions=mysql_sessions,redis=redis)
    redis.eval.assert_awaited_once()
    async with mysql_sessions() as db:
        rel=await db.scalar(select(Relationship));assert rel.future_action is None and rel.proactive_times==1

async def test_success_effect_recovery_scans_original_day_after_reconcile_window(mysql_sessions,monkeypatch):
    from backend.services.future_handler import FutureSlotHandler
    import backend.services.future_handler as handler_module
    import backend.redis_client
    from unittest.mock import AsyncMock
    slot,h=await setup(mysql_sessions);await success(h,mysql_sessions,'fallback')
    yesterday=datetime.utcnow()-timedelta(days=1)
    async with mysql_sessions() as db:
        row=await db.get(FutureConsumption,h.consume_id)
        row.accepted_at=yesterday;row.deadline_at=yesterday+timedelta(seconds=180)
        row.decision_at=yesterday+timedelta(seconds=179);row.terminal_at=row.decision_at
        row.reconcile_until=yesterday+timedelta(seconds=240)
        effect=await life.effect_row(db,h.user_id,h.consume_id,'agent_count');effect.effect_date=yesterday.date()
        await db.commit()
    redis=AsyncMock();monkeypatch.setattr(backend.redis_client,'get_redis',AsyncMock(return_value=redis))
    monkeypatch.setattr(life,'async_session_maker',mysql_sessions);monkeypatch.setattr(handler_module,'async_session_maker',mysql_sessions)
    await FutureSlotHandler()._reconcile_pending()
    redis.eval.assert_awaited_once()
    assert redis.eval.call_args.args[3].endswith(yesterday.strftime('%Y-%m-%d'))
    async with mysql_sessions() as db:
        assert (await life.effect_row(db,h.user_id,h.consume_id,'agent_count')).state=='done'
        assert (await db.scalar(select(Relationship))).proactive_times==1

async def test_due_scan_does_not_restart_exhausted_original_consume(mysql_sessions,monkeypatch,caplog):
    from backend.services.future_handler import FutureSlotHandler
    import backend.services.future_handler as handler_module
    from unittest.mock import AsyncMock
    slot,h=await setup(mysql_sessions)
    async with mysql_sessions() as db:
        row=await db.get(FutureConsumption,h.consume_id)
        row.deadline_at=datetime.utcnow()-timedelta(seconds=61);row.accepted_at=row.deadline_at-timedelta(seconds=180)
        row.reconcile_until=row.deadline_at+timedelta(seconds=60);row.phase='commit_unknown'
        await db.commit()
    execute=AsyncMock(side_effect=AssertionError('cannot restart old consumption'))
    monkeypatch.setattr(handler_module,'execute_step8_subchain',execute)
    monkeypatch.setattr(handler_module,'async_session_maker',mysql_sessions)
    handler=FutureSlotHandler()
    assert await handler.scan_and_consume()==0
    assert await handler.scan_and_consume()==0
    execute.assert_not_awaited()
    assert sum('future_reconcile_exhausted' in r.message for r in caplog.records)==1
    async with mysql_sessions() as db:
        row=await db.get(FutureConsumption,h.consume_id)
        assert row.state=='pending' and (await life.result_for(db,row)).terminal=='unverified'
        assert (await db.scalar(select(Relationship))).future_action==slot.action
    # Same-value ABA is a fresh version and remains a legitimate scan candidate.
    async with mysql_sessions() as db:
        rel=await db.scalar(select(Relationship));rel.future_slot_version+=1;await db.commit()
    redis=AsyncMock();redis.exists.return_value=False
    monkeypatch.setattr(handler_module,'get_redis',AsyncMock(return_value=redis))
    monkeypatch.setattr(handler_module.agent_service,'calculate_action_score',AsyncMock(return_value=8))
    execute.side_effect=None;execute.return_value=life.Result(None,'unverified')
    assert await handler.scan_and_consume()==0
    execute.assert_awaited_once()
    assert execute.call_args.kwargs['slot'].version==slot.version+1
