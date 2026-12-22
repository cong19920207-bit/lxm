"""Real independent MySQL transactions; external models are controlled at adapters."""
import asyncio
from datetime import datetime,timedelta
import os
import uuid
import pytest
from sqlalchemy import select,func,text
from tests.test_memory_config_mysql import mysql_sessions
from backend.models.user import User
from backend.models.chat_lifecycle import ChatGeneration,ChatSubmission,ChatMessageState
from backend.models.conversation_log import ConversationLog
from backend.services import chat_lifecycle as life
pytestmark=[pytest.mark.asyncio,pytest.mark.skipif(os.getenv('RUN_M3_MYSQL_TESTS')!='1',reason='isolated MySQL opt in')]

async def seed(sessions):
    async with sessions() as db:
        user=User(username=uuid.uuid4().hex[:20],password_hash='test')
        db.add(user);await db.commit();return user.id

async def admission(sessions,uid,key,content='hello',operation='send'):
    async with sessions() as db:return await life.admit(db,uid,operation,key,content=content)

async def ready(sessions,uid,gid):
    async with sessions() as db:
        gen=await db.get(ChatGeneration,gid);gen.next_dispatch_at=datetime.utcnow()-timedelta(seconds=1);await db.commit()
    return await life.claim(uid,gid,sessions=sessions)

async def test_concurrent_identity_and_rollback_do_not_replace_old(mysql_sessions):
    uid=await seed(mysql_sessions)
    a,b=await asyncio.gather(admission(mysql_sessions,uid,'same'),admission(mysql_sessions,uid,'same'))
    assert a.generation_id==b.generation_id and a.repeated!=b.repeated
    with pytest.raises(life.AdmissionError) as exc:await admission(mysql_sessions,uid,'same','different')
    assert exc.value.code==10109
    async with mysql_sessions() as db:
        assert await db.scalar(select(func.count()).select_from(ConversationLog))==1
        assert (await life.read_status(db,uid,'send','same'))['processing_state']=='pending'

async def test_success_is_durable_and_replayable(mysql_sessions):
    uid=await seed(mysql_sessions);a=await admission(mysql_sessions,uid,'a');h=await ready(mysql_sessions,uid,a.generation_id)
    marker=str(uuid.uuid4());rid=str(uuid.uuid4())
    assert await life.commit_success(h,marker,messages=[{'content':'reply'}],emotion={'label':'平静','confidence':1},round_id=rid,sessions=mysql_sessions)=='success'
    async with mysql_sessions() as db:
        status=await life.read_status(db,uid,'send','a')
        assert status['processing_state']=='success' and status['result']['round_id']==rid
        assert status['result']['messages'][0]['content']=='reply'
        assert not status['can_resend']
    assert not await life.fail(h,'llm_failed',sessions=mysql_sessions)

@pytest.mark.parametrize('first,second,operation', [
    ('h5','open','send'), ('open','h5','send'), ('open','h5','resend'), ('open','open','resend'), ('h5','open','resend'),
])
async def test_unread_per_bubble_across_channels_and_expired_submission(mysql_sessions,first,second,operation):
    from backend.services.chat_unread import unread_summary
    uid = await seed(mysql_sessions)
    async with mysql_sessions() as db:
        original = await life.admit(db,uid,'send','first',content='first',channel=first)
    if operation == 'resend':
        handle = await ready(mysql_sessions,uid,original.generation_id)
        await life.fail(handle,'llm_failed',sessions=mysql_sessions)
        async with mysql_sessions.begin() as db:
            sub = await db.scalar(select(ChatSubmission).where(ChatSubmission.user_id == uid))
            sub.expires_at = datetime.utcnow() - timedelta(seconds=1)
        await life.expire_submissions(sessions=mysql_sessions)
        async with mysql_sessions() as db:
            assert (await life.read_status(db,uid,'send','first'))['admission_state'] == 'expired'
    async with mysql_sessions() as db:
        current = await life.admit(db,uid,operation,'second',content='second' if operation=='send' else None,channel=second)
    handle = await ready(mysql_sessions,uid,current.generation_id)
    await life.commit_success(handle,str(uuid.uuid4()),messages=[{'content':'一'},{'content':'二'}],
                              emotion={},round_id=str(uuid.uuid4()),sessions=mysql_sessions)
    async with mysql_sessions() as db:
        assert (await unread_summary(db,uid))['count'] == 2


async def test_handover_and_atomic_save_failure(mysql_sessions,monkeypatch):
    from backend.services import timeline_seq_service
    uid=await seed(mysql_sessions);a=await admission(mysql_sessions,uid,'a');h=await ready(mysql_sessions,uid,a.generation_id)
    original=timeline_seq_service.allocate_sort_seq
    async def broken(*args,**kw):raise RuntimeError('injected_save_failure')
    monkeypatch.setattr(timeline_seq_service,'allocate_sort_seq',broken)
    with pytest.raises(RuntimeError):await admission(mysql_sessions,uid,'b')
    monkeypatch.setattr(timeline_seq_service,'allocate_sort_seq',original)
    async with mysql_sessions() as db:
        assert (await db.get(ChatGeneration,a.generation_id)).state=='pending'
        assert await db.scalar(select(func.count()).select_from(ChatSubmission))==1
    b=await admission(mysql_sessions,uid,'b')
    assert not await life.fail(h,'llm_failed',sessions=mysql_sessions)
    async with mysql_sessions() as db:
        status=await life.read_status(db,uid,'send','a')
        assert status['accepted_generation_id']==a.generation_id and status['effective_generation_id']==b.generation_id
        assert status['processing_state']=='pending'
        assert len(status['source_messages'])==1
    repeated=await admission(mysql_sessions,uid,'a')
    assert repeated.repeated and repeated.generation_id==b.generation_id

async def test_resend_quota_dedupe_and_no_new_user(mysql_sessions):
    uid=await seed(mysql_sessions);a=await admission(mysql_sessions,uid,'a');h=await ready(mysql_sessions,uid,a.generation_id)
    assert await life.fail(h,'prompt_budget_exceeded',sessions=mysql_sessions)
    for key in ('r1','r2'):
        r=await admission(mysql_sessions,uid,key,operation='resend')
        repeat=await admission(mysql_sessions,uid,key,operation='resend')
        assert repeat.generation_id==r.generation_id
        rh=await ready(mysql_sessions,uid,r.generation_id);await life.fail(rh,'llm_failed',sessions=mysql_sessions)
    with pytest.raises(life.AdmissionError) as exc:await admission(mysql_sessions,uid,'r3',operation='resend')
    assert exc.value.code==10105
    async with mysql_sessions() as db:
        assert await db.scalar(select(func.count()).select_from(ConversationLog))==1
        status=await life.read_status(db,uid,'send','a')
        assert status['processing_state']=='failed'

async def set_deadline(sessions,gid,seconds):
    async with sessions() as db:
        gen=await db.get(ChatGeneration,gid)
        gen.deadline_at=await life.db_now(db)+timedelta(seconds=seconds)
        gen.accepted_at=gen.deadline_at-timedelta(seconds=180)
        gen.reconcile_until=gen.deadline_at+timedelta(seconds=60)
        gen.lease_until=gen.deadline_at
        await db.commit()

@pytest.mark.parametrize('offset',[0,-.01])
async def test_no_first_success_at_or_after_deadline(mysql_sessions,offset):
    uid=await seed(mysql_sessions);a=await admission(mysql_sessions,uid,'a');h=await ready(mysql_sessions,uid,a.generation_id)
    await set_deadline(mysql_sessions,a.generation_id,offset)
    with pytest.raises(life.LostOwnership):
        await life.commit_success(h,str(uuid.uuid4()),messages=[{'content':'late'}],emotion={},round_id=str(uuid.uuid4()),sessions=mysql_sessions)
    assert await life.reconcile(uid,a.generation_id,sessions=mysql_sessions)=='failed'
    async with mysql_sessions() as db:
        assert await db.scalar(select(func.count()).select_from(ConversationLog).where(ConversationLog.role=='assistant'))==0
        assert (await life.read_status(db,uid,'send','a'))['can_resend']

async def test_fresh_select_to_cas_crossing_deadline_rolls_back_results(mysql_sessions):
    uid=await seed(mysql_sessions);a=await admission(mysql_sessions,uid,'a');h=await ready(mysql_sessions,uid,a.generation_id)
    await set_deadline(mysql_sessions,a.generation_id,.3)
    async def wait_between_statements(db):await db.execute(text('SELECT SLEEP(0.4)'))
    with pytest.raises(life.LostOwnership):
        await life.commit_success(h,str(uuid.uuid4()),messages=[{'content':'late'}],emotion={},round_id=str(uuid.uuid4()),sessions=mysql_sessions,before_cas=wait_between_statements)
    async with mysql_sessions() as db:
        assert (await db.get(ChatGeneration,a.generation_id)).reason=='deadline_exceeded'
        assert await db.scalar(select(func.count()).select_from(ConversationLog).where(ConversationLog.role=='assistant'))==0

async def test_success_before_deadline_with_commit_receipt_after_deadline(mysql_sessions):
    uid=await seed(mysql_sessions);a=await admission(mysql_sessions,uid,'a');h=await ready(mysql_sessions,uid,a.generation_id)
    await set_deadline(mysql_sessions,a.generation_id,.4)
    async def wait_after_cas(db):await db.execute(text('SELECT SLEEP(0.5)'))
    assert await life.commit_success(h,str(uuid.uuid4()),messages=[{'content':'on time'}],emotion={},round_id=str(uuid.uuid4()),sessions=mysql_sessions,after_cas=wait_after_cas)=='success'
    assert await life.reconcile(uid,a.generation_id,sessions=mysql_sessions)=='success'
    async with mysql_sessions() as db:
        gen=await db.get(ChatGeneration,a.generation_id)
        assert gen.decision_at<gen.deadline_at<gen.commit_observed_at

@pytest.mark.parametrize('count',[1,2,3,4])
@pytest.mark.parametrize('phase',['admitted','remote','commit_receipt'])
async def test_small_pending_crash_recovers_original_identity_deadline(mysql_sessions,count,phase):
    from backend.services.chat_lifecycle_runtime import scan_once
    from unittest.mock import AsyncMock
    uid=await seed(mysql_sessions)
    for i in range(count):a=await admission(mysql_sessions,uid,str(i))
    async with mysql_sessions() as db:original=(await db.get(ChatGeneration,a.generation_id)).deadline_at
    if phase!='admitted':
        h=await ready(mysql_sessions,uid,a.generation_id)
        if phase=='remote':await life.renew(h,sessions=mysql_sessions,remote=True)
        else:await life.commit_success(h,str(uuid.uuid4()),messages=[{'content':'saved'}],emotion={},round_id=str(uuid.uuid4()),sessions=mysql_sessions)
    if phase!='commit_receipt':await set_deadline(mysql_sessions,a.generation_id,-1)
    callback=AsyncMock()
    await scan_once(callback,sessions=mysql_sessions)
    async with mysql_sessions() as db:
        for i in range(count):
            status=await life.read_status(db,uid,'send',str(i))
            assert status['processing_state']==('success' if phase=='commit_receipt' else 'failed')
        gen=await db.get(ChatGeneration,a.generation_id)
        assert gen.deadline_at<=original
        assert await db.scalar(select(func.count()).select_from(ConversationLog).where(ConversationLog.role=='assistant'))==(1 if phase=='commit_receipt' else 0)
    callback.assert_not_called()

async def test_old_lease_owner_cannot_renew_release_or_commit_new_owner(mysql_sessions):
    uid=await seed(mysql_sessions);a=await admission(mysql_sessions,uid,'a');h=await ready(mysql_sessions,uid,a.generation_id)
    async with mysql_sessions() as db:
        gen=await db.get(ChatGeneration,a.generation_id);gen.lease_until=datetime.utcnow()-timedelta(seconds=1);await db.commit()
    assert await life.reconcile(uid,a.generation_id,sessions=mysql_sessions)=='pending'
    new=await life.claim(uid,a.generation_id,sessions=mysql_sessions)
    assert new.epoch==h.epoch+1 and new.deadline_at==h.deadline_at
    assert not await life.renew(h,sessions=mysql_sessions)
    assert not await life.fail(h,'llm_failed',sessions=mysql_sessions)
    with pytest.raises(life.LostOwnership):await life.prepare_commit(h,str(uuid.uuid4()),sessions=mysql_sessions)
    assert await life.renew(new,sessions=mysql_sessions)

async def test_commit_acknowledgment_lost_uses_same_marker(mysql_sessions):
    from sqlalchemy.ext.asyncio import AsyncSession,async_sessionmaker
    uid=await seed(mysql_sessions);a=await admission(mysql_sessions,uid,'a');h=await ready(mysql_sessions,uid,a.generation_id)
    marker=str(uuid.uuid4());rid=str(uuid.uuid4())
    class LostAck(AsyncSession):
        async def commit(self):
            success=any(isinstance(o,ChatGeneration) and o.state=='success' for o in self.identity_map.values())
            await super().commit()
            if success:raise ConnectionError('injected_lost_ack')
    sessions=async_sessionmaker(mysql_sessions.kw['bind'],class_=LostAck,expire_on_commit=False)
    assert await life.commit_success(h,marker,messages=[{'content':'saved'}],emotion={},round_id=rid,sessions=sessions)=='success'
    async with mysql_sessions() as db:
        gen=await db.get(ChatGeneration,a.generation_id)
        assert gen.commit_marker==marker and gen.round_id==rid
        assert await db.scalar(select(func.count()).select_from(ConversationLog).where(ConversationLog.role=='assistant'))==1

async def test_query_projection_is_read_only_current_and_user_isolated(mysql_sessions):
    uid=await seed(mysql_sessions);other=await seed(mysql_sessions)
    a=await admission(mysql_sessions,uid,'same');b=await admission(mysql_sessions,uid,'b')
    await admission(mysql_sessions,other,'same')
    async with mysql_sessions() as db:
        status=await life.read_status(db,uid,'send','same');mid=status['source_messages'][0]['id']
        before=await db.scalar(select(func.count()).select_from(ChatGeneration))
        projected=await life.project_chat_message_states(uid,[('conversation',mid),('agent',mid)],db)
        assert projected[('conversation',mid)]['state_revision']==status['state_revision']
        assert ('agent',mid) not in projected
        assert (await life.read_status(db,other,'send','b'))['admission_state']=='not_found'
        assert not db.dirty and not db.new
        assert await db.scalar(select(func.count()).select_from(ChatGeneration))==before

async def test_lock_wait_crossing_deadline_cannot_reuse_statement_time(mysql_sessions):
    uid=await seed(mysql_sessions);a=await admission(mysql_sessions,uid,'a');h=await ready(mysql_sessions,uid,a.generation_id)
    await set_deadline(mysql_sessions,a.generation_id,.4)
    async with mysql_sessions() as holder:
        await life.lock_user(holder,uid)
        task=asyncio.create_task(life.commit_success(h,str(uuid.uuid4()),messages=[{'content':'too late'}],emotion={},round_id=str(uuid.uuid4()),sessions=mysql_sessions))
        await asyncio.sleep(.5);await holder.rollback()
    with pytest.raises(life.LostOwnership):await task
    assert await life.reconcile(uid,a.generation_id,sessions=mysql_sessions)=='failed'

@pytest.mark.parametrize('count',[1,3])
async def test_original_multibubble_round_emotion_and_timeline_semantics(mysql_sessions,count):
    from backend.models.emotion_log import EmotionLog
    from backend.services.timeline_read_service import get_timeline
    uid=await seed(mysql_sessions)
    await admission(mysql_sessions,uid,'a','first');a=await admission(mysql_sessions,uid,'b','second')
    h=await ready(mysql_sessions,uid,a.generation_id);rid=str(uuid.uuid4())
    expected=['回复'+str(i) for i in range(count)]
    assert await life.commit_success(h,str(uuid.uuid4()),messages=[{'content':v} for v in expected],emotion={'label':'开心','confidence':.9},round_id=rid,sessions=mysql_sessions)=='success'
    async with mysql_sessions() as db:
        users=list((await db.scalars(select(ConversationLog).where(ConversationLog.user_id==uid,ConversationLog.role=='user'))).all())
        assistants=list((await db.scalars(select(ConversationLog).where(ConversationLog.user_id==uid,ConversationLog.role=='assistant').order_by(ConversationLog.sort_seq))).all())
        assert all(r.delivery_status=='delivered' and r.round_id==rid for r in users)
        assert [r.content for r in assistants]==expected and all(r.round_id==rid for r in assistants)
        assert [r.sort_seq for r in assistants]==list(range(3,3+count))
        emotion=await db.scalar(select(EmotionLog).where(EmotionLog.round_id==rid))
        assert emotion.conversation_id==users[0].id and emotion.emotion_label=='开心'
        timeline=await get_timeline(uid,db,cursor=None,limit=20)
        actual=sorted([m for m in timeline['items'] if m['source']=='assistant'],key=lambda m:m['sort_seq'])
        assert [m['content'] for m in actual]==expected
        assert all(m['delivery_status'] is None and m['skipped_in_prompt'] is None for m in actual)

async def test_read_failures_and_expired_deadline_are_unknown_not_failure(mysql_sessions,monkeypatch):
    from unittest.mock import AsyncMock
    uid=await seed(mysql_sessions);a=await admission(mysql_sessions,uid,'a');await set_deadline(mysql_sessions,a.generation_id,-1)
    async with mysql_sessions() as db:
        status=await life.read_status(db,uid,'send','a')
        assert status['processing_state']=='unverified' and status['status_reason']=='deadline_unverified'
        assert not status['can_resend']
        assert (await db.get(ChatGeneration,a.generation_id)).state=='pending'
        monkeypatch.setattr(db,'execute',AsyncMock(side_effect=ConnectionError('fixture')))
        unknown=await life.read_status(db,uid,'send','a')
        assert unknown['admission_state']=='unverified' and unknown['processing_state']=='unverified'
        assert not unknown['can_resend'] and unknown['state_revision'] is None
        projection=await life.project_chat_message_states(uid,[('conversation',1)],db)
        assert projection[('conversation',1)]['state_origin']=='unavailable'

async def test_retention_tombstones_only_confirmed_no_live_handover(mysql_sessions):
    from backend.models.chat_lifecycle import ChatSubmission
    uid=await seed(mysql_sessions);a=await admission(mysql_sessions,uid,'a');h=await ready(mysql_sessions,uid,a.generation_id)
    async with mysql_sessions() as db:
        sub=await db.scalar(select(ChatSubmission));sub.expires_at=datetime.utcnow()-timedelta(seconds=1);await db.commit()
    await life.expire_submissions(sessions=mysql_sessions)
    async with mysql_sessions() as db:assert (await life.read_status(db,uid,'send','a'))['admission_state']=='accepted'
    await life.fail(h,'llm_failed',sessions=mysql_sessions)
    await life.expire_submissions(sessions=mysql_sessions)
    async with mysql_sessions() as db:
        expired=await life.read_status(db,uid,'send','a');assert expired['admission_state']=='expired' and not expired['can_resend']
    with pytest.raises(life.AdmissionError) as exc:await admission(mysql_sessions,uid,'a')
    assert exc.value.code==10110

async def test_scanner_dispatch_before_remote_preserves_original_deadline(mysql_sessions):
    from backend.services import chat_lifecycle_runtime as runtime
    uid=await seed(mysql_sessions);a=await admission(mysql_sessions,uid,'a')
    async with mysql_sessions() as db:
        gen=await db.get(ChatGeneration,a.generation_id);gen.next_dispatch_at=datetime.utcnow()-timedelta(seconds=1)
        original=gen.deadline_at;await db.commit()
    received=[];done=asyncio.Event()
    async def worker(user_id,generation_id):
        received.append(await life.claim(user_id,generation_id,sessions=mysql_sessions));done.set()
    await runtime.scan_once(worker,sessions=mysql_sessions)
    await asyncio.wait_for(done.wait(),3)
    assert len(received)==1 and received[0].generation_id==a.generation_id and received[0].deadline_at==original


async def test_predispatch_reclaim_pins_step5_across_publication_and_history_cleanup(mysql_sessions, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from backend.models.admin_config import AdminConfig
    from backend.services import admin_config_service as admin, step5_reply_config as replies
    from backend.services.memory_router_records import summary_item

    uid = await seed(mysql_sessions)
    admitted = await admission(mysql_sessions, uid, 'reclaimed-config')
    gid = admitted.generation_id
    async with mysql_sessions() as db:
        db.add(AdminConfig(config_key=replies.KEY, config_value='旧正文', version=1, is_active=True))
        gen = await db.get(ChatGeneration, gid)
        gen.next_dispatch_at = datetime.utcnow() - timedelta(seconds=1)
        await db.commit()
    first = await life.claim(uid, gid, sessions=mysql_sessions, freeze_reply=True)
    before = replies.resolve(*first.reply_version)
    assert (before.content, before.version, before.thinking_enabled) == ('旧正文', 1, False)

    # A small history limit exercises the same pruning query as the 21st publication.
    monkeypatch.setattr(admin, '_MAX_HISTORY_VERSIONS', 1)
    monkeypatch.setattr(admin, 'get_redis', AsyncMock(return_value=AsyncMock()))
    monkeypatch.setattr(admin, 'log_operation', AsyncMock())
    async with mysql_sessions() as db:
        await replies.publish(db, replies.resolve({'content':'新正文', 'model_id':replies.CHARACTER_MODEL,
                                                   'thinking_enabled':True}), SimpleNamespace(id=1, username='fixture'), None)
        gen = await db.get(ChatGeneration, gid)
        assert not summary_item(gen)['trace_available']
        gen.lease_until = datetime.utcnow() - timedelta(seconds=1)
        await db.commit()
    await life.reconcile(uid, gid, sessions=mysql_sessions)
    second = await life.claim(uid, gid, sessions=mysql_sessions, freeze_reply=True)
    assert second.epoch > first.epoch and replies.resolve(*second.reply_version) == before
    async with mysql_sessions() as db:
        current = await replies.active(db)
        assert current.model_id == replies.CHARACTER_MODEL and current.thinking_enabled and current.version == 2

async def test_admission_commit_receipt_loss_never_duplicates_user(mysql_sessions,monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession,async_sessionmaker
    uid=await seed(mysql_sessions)
    class LostAdmissionAck(AsyncSession):
        async def commit(self):
            await super().commit();raise ConnectionError('controlled_admission_ack_loss')
    sessions=async_sessionmaker(mysql_sessions.kw['bind'],class_=LostAdmissionAck,expire_on_commit=False)
    monkeypatch.setattr(life,'async_session_maker',mysql_sessions)
    async with sessions() as db:a=await life.admit(db,uid,'send','lost',content='persisted')
    b=await admission(mysql_sessions,uid,'lost','persisted')
    assert a.generation_id==b.generation_id and a.repeated and b.repeated
    async with mysql_sessions() as db:assert await db.scalar(select(func.count()).select_from(ConversationLog))==1

async def test_projection_legacy_success_failure_pending_and_unattached_superseded(mysql_sessions):
    uid=await seed(mysql_sessions)
    async with mysql_sessions() as db:
        rows=[]
        for i,value in enumerate(['delivered','failed_timeout','pending_llm']):
            row=ConversationLog(user_id=uid,role='user',content='legacy',sort_seq=i+1,delivery_status=value);db.add(row);rows.append(row)
        await db.commit();ids=[r.id for r in rows]
    async with mysql_sessions() as db:
        p=await life.project_chat_message_states(uid,[('conversation',i) for i in ids],db)
        assert [p[('conversation',i)]['processing_state'] for i in ids]==['success','failed','unverified']
        assert all(v['state_origin']=='legacy' and v['state_revision'] is None for v in p.values())
    # Separate user avoids changing the legacy rows during admission.
    uid=await seed(mysql_sessions);a=await admission(mysql_sessions,uid,'a')
    async with mysql_sessions() as db:
        us=await life.lock_user(db,uid);gen=await life.locked_generation(db,uid,a.generation_id)
        await life._terminal(db,us,gen,'superseded','generation_superseded',await life.db_now(db));await db.commit()
    async with mysql_sessions() as db:
        s=await life.read_status(db,uid,'send','a');assert s['processing_state']=='superseded' and not s['can_resend']


from backend.models.memory_control import MemoryRuntimeFence
from backend.services.memory_business_guard import business_epoch

@pytest.mark.asyncio
async def test_active_fence_concurrent_duplicate_uses_fresh_locked_view(mysql_sessions, monkeypatch):
    uid=await seed(mysql_sessions)
    env='isolated:review014-'+uuid.uuid4().hex[:12]
    target=b'r'*32
    async with mysql_sessions() as db:
        db.add(MemoryRuntimeFence(environment_id=env,target_epoch=1,target_fingerprint=target,mode='active'))
        await db.commit()
    monkeypatch.setenv('MEMORY_RUNTIME_ENVIRONMENT_ID',env)
    token=business_epoch.set(dict(environment_id=env,target_epoch=1,target_fingerprint=target.hex()))
    observed=asyncio.Event()
    try:
        async with mysql_sessions() as first, mysql_sessions() as second:
            await life.lock_user(first,uid)
            original_scalar=second.scalar
            async def instrument(stmt,*args,**kwargs):
                result=await original_scalar(stmt,*args,**kwargs)
                if 'memory_runtime_fence' in str(stmt) and getattr(stmt,'_for_update_arg',None) is None:
                    observed.set()
                return result
            monkeypatch.setattr(second,'scalar',instrument)
            pending=asyncio.create_task(life.admit(second,uid,'send','same',content='hello'))
            await asyncio.wait_for(observed.wait(),2)
            accepted=await life.admit(first,uid,'send','same',content='hello')
            try:
                repeated=await asyncio.wait_for(pending,3)
            except Exception as exc:
                print('REVIEW_DUPLICATE_EXCEPTION',type(exc).__name__,str(exc).splitlines()[0])
                raise
            assert repeated.repeated and repeated.generation_id==accepted.generation_id
    finally:
        business_epoch.reset(token)

@pytest.mark.asyncio
async def test_confirmed_commit_is_not_downgraded_by_followup_read_outage(mysql_sessions):
    uid=await seed(mysql_sessions)
    accepted=await admission(mysql_sessions,uid,'known-success')
    handle=await ready(mysql_sessions,uid,accepted.generation_id)
    opened=0
    def sessions():
        nonlocal opened
        opened+=1
        if opened==3:raise ConnectionError('controlled_post_commit_read_outage')
        return mysql_sessions()
    outcome=await life.commit_success(handle,str(uuid.uuid4()),messages=[{'content':'saved'}],emotion={},round_id=str(uuid.uuid4()),sessions=sessions)
    async with mysql_sessions() as db:
        generation=await db.get(ChatGeneration,accepted.generation_id)
        count=await db.scalar(select(func.count()).select_from(ConversationLog).where(ConversationLog.role=='assistant'))
        print('REVIEW_COMMIT_OUTCOME',outcome,'DB_STATE',generation.state,'ASSISTANT_COUNT',count)
        assert generation.state=='success' and count==1
    assert outcome=='success', 'Acknowledged success must survive optional later observation failure'

@pytest.mark.asyncio
async def test_active_fence_concurrent_distinct_preserves_pending_handover(mysql_sessions, monkeypatch):
    uid=await seed(mysql_sessions)
    env='isolated:review014-'+uuid.uuid4().hex[:12]
    target=b'r'*32
    async with mysql_sessions() as db:
        db.add(MemoryRuntimeFence(environment_id=env,target_epoch=1,target_fingerprint=target,mode='active'))
        await db.commit()
    monkeypatch.setenv('MEMORY_RUNTIME_ENVIRONMENT_ID',env)
    token=business_epoch.set(dict(environment_id=env,target_epoch=1,target_fingerprint=target.hex()))
    observed=asyncio.Event()
    try:
        async with mysql_sessions() as first, mysql_sessions() as second:
            await life.lock_user(first,uid)
            original_scalar=second.scalar
            async def instrument(stmt,*args,**kwargs):
                result=await original_scalar(stmt,*args,**kwargs)
                if 'memory_runtime_fence' in str(stmt) and getattr(stmt,'_for_update_arg',None) is None:
                    observed.set()
                return result
            monkeypatch.setattr(second,'scalar',instrument)
            pending=asyncio.create_task(life.admit(second,uid,'send','distinct',content='hello'))
            await asyncio.wait_for(observed.wait(),2)
            accepted=await life.admit(first,uid,'send','same',content='hello')
            try:
                repeated=await asyncio.wait_for(pending,3)
            except Exception as exc:
                print('REVIEW_DUPLICATE_EXCEPTION',type(exc).__name__,str(exc).splitlines()[0])
                raise
            async with mysql_sessions() as verify:
                status=await life.read_status(verify,uid,'send','same')
                print('REVIEW_HANDOVER',status['processing_state'],status['effective_generation_id'],'EXPECTED',repeated.generation_id)
                assert status['effective_generation_id']==repeated.generation_id
                assert status['processing_state']=='pending'
    finally:
        business_epoch.reset(token)


@pytest.mark.parametrize('head_state',['pending','tombstone'])
async def test_retention_protected_head_over_batch_does_not_starve_later(mysql_sessions,monkeypatch,head_state):
    monkeypatch.setattr(life,'_retention_after_id',0)
    uid=await seed(mysql_sessions);first=await admission(mysql_sessions,uid,'protected')
    now=datetime.utcnow();expired=now-timedelta(seconds=10)
    async with mysql_sessions() as db:
        original=await db.scalar(select(ChatSubmission));original.expires_at=expired
        # 101 earlier protected identities: no test-only scheduler bypass.
        for i in range(100):
            db.add(ChatSubmission(user_id=uid,operation='send',request_id=f'head-{i}'.encode(),
                client_key_present=True,channel='h5',fingerprint=life.send_fingerprint('hello'),fingerprint_version=1,
                accepted_generation_id=first.generation_id,accepted_at=now,expires_at=expired,
                tombstone_until=now+timedelta(days=30),record_state='active'))
        await db.commit()
        if head_state=='tombstone':
            from backend.models.chat_lifecycle import ChatSubmissionMessage
            from sqlalchemy import delete
            await db.execute(delete(ChatSubmissionMessage).where(ChatSubmissionMessage.user_id==uid))
            for sub in (await db.execute(select(ChatSubmission))).scalars():
                sub.record_state='tombstone';sub.fingerprint=None;sub.fingerprint_version=None;sub.accepted_generation_id=None
            await db.commit()
    other=await seed(mysql_sessions);later=await admission(mysql_sessions,other,'later')
    handle=await ready(mysql_sessions,other,later.generation_id)
    assert await life.fail(handle,'llm_failed',sessions=mysql_sessions)
    async with mysql_sessions() as db:
        target=await db.scalar(select(ChatSubmission).where(ChatSubmission.user_id==other));target.expires_at=expired
        sid=target.id;await db.commit()
    await life.expire_submissions(sessions=mysql_sessions)
    await life.expire_submissions(sessions=mysql_sessions)
    async with mysql_sessions() as db:
        assert (await db.get(ChatSubmission,sid)).record_state=='tombstone'
        states=list((await db.execute(select(ChatSubmission.record_state).where(ChatSubmission.user_id==uid))).scalars())
        assert len(states)==101 and set(states)==({'active'} if head_state=='pending' else {'tombstone'})
        assert (await db.get(ChatGeneration,first.generation_id)).state=='pending'
        target=await db.get(ChatSubmission,sid);target.tombstone_until=expired;await db.commit()
    # The cursor wraps and deletion-due tombstones remain eligible.
    for _ in range(3):await life.expire_submissions(sessions=mysql_sessions)
    async with mysql_sessions() as db:assert await db.get(ChatSubmission,sid) is None

async def test_admission_existing_snapshot_does_not_reopen_completed_window(mysql_sessions,monkeypatch):
    uid=await seed(mysql_sessions);accepted=await admission(mysql_sessions,uid,'completed')
    handle=await ready(mysql_sessions,uid,accepted.generation_id)
    env='isolated:cached014-'+uuid.uuid4().hex[:12];target=b'c'*32
    async with mysql_sessions() as db:
        db.add(MemoryRuntimeFence(environment_id=env,target_epoch=1,target_fingerprint=target,mode='active'));await db.commit()
    monkeypatch.setenv('MEMORY_RUNTIME_ENVIRONMENT_ID',env)
    token=business_epoch.set(dict(environment_id=env,target_epoch=1,target_fingerprint=target.hex()))
    try:
        async with mysql_sessions() as stale:
            cached_user=await stale.scalar(select(ConversationLog).where(ConversationLog.role=='user'))
            cached_state=await stale.get(ChatMessageState,cached_user.id)
            cached_sub=await life.find_submission(stale,uid,'send','completed')
            assert cached_user.delivery_status=='pending_llm' and cached_state.processing_state=='pending'
            assert await life.commit_success(handle,str(uuid.uuid4()),messages=[{'content':'done'}],emotion={},round_id=str(uuid.uuid4()),sessions=mysql_sessions)=='success'
            newer=await life.admit(stale,uid,'send','newer',content='new input')
            assert not newer.repeated
        async with mysql_sessions() as db:
            old=await life.read_status(db,uid,'send','completed')
            assert old['processing_state']=='success' and old['effective_generation_id']==accepted.generation_id
            from backend.models.chat_lifecycle import ChatGenerationMessage
            ids=list((await db.execute(select(ChatGenerationMessage.conversation_id).where(ChatGenerationMessage.generation_id==newer.generation_id))).scalars())
            assert len(ids)==1 and cached_user.id not in ids
            assert (await db.get(ConversationLog,cached_user.id)).delivery_status=='delivered'
    finally:business_epoch.reset(token)
