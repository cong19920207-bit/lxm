"""Actual H5/Open/Admin routing on isolated MySQL; external model responses controlled."""
import asyncio
from contextlib import AsyncExitStack
from datetime import datetime,timedelta
import os
from unittest.mock import AsyncMock
import uuid
import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport,AsyncClient
from sqlalchemy import select,func
from tests.test_memory_config_mysql import mysql_sessions
from tests.test_chat_lifecycle_mysql import seed
from backend.database import get_db
from backend.models.memory_control import MemoryRuntimeFence
from backend.models.chat_lifecycle import ChatGeneration,ChatLifecycleEffect
from backend.models.conversation_log import ConversationLog
from backend.services import chat_lifecycle as life
from backend.services.chat_memory_pipeline import build_main_prompt as real_build_main_prompt, call_main_model as real_call_main_model
from backend.services.memory_business_guard import business_epoch
pytestmark=[pytest.mark.asyncio,pytest.mark.skipif(os.getenv('RUN_M3_MYSQL_TESTS')!='1',reason='isolated MySQL opt in')]

@pytest_asyncio.fixture
async def api_case(mysql_sessions,monkeypatch):
    from backend.routers import chat
    from backend.routers.open import chat as open_chat
    from backend.utils.auth_middleware import get_current_user
    from backend.utils.open_api_auth import get_current_user_by_api_key
    from backend.services import chat_service,chat_lifecycle_runtime,chat_memory_pipeline
    from backend.services.memory_business_guard import BusinessMaintenanceMiddleware
    import backend.database
    uid=await seed(mysql_sessions)
    env='isolated:chat-'+uuid.uuid4().hex[:12];target=b'c'*32
    async with mysql_sessions() as db:
        db.add(MemoryRuntimeFence(environment_id=env,target_epoch=1,target_fingerprint=target,mode='active'));await db.commit()
    monkeypatch.setenv('MEMORY_RUNTIME_ENVIRONMENT_ID',env)
    token=business_epoch.set(dict(environment_id=env,target_epoch=1,target_fingerprint=target.hex()))
    for module in (chat,chat_service,life,chat_lifecycle_runtime,chat_memory_pipeline,backend.database):
        monkeypatch.setattr(module,'async_session_maker',mysql_sessions)
    app=FastAPI();app.add_middleware(BusinessMaintenanceMiddleware);app.include_router(chat.router);app.include_router(open_chat.router)
    async def db_dep():
        async with mysql_sessions() as db:yield db
    app.dependency_overrides[get_db]=db_dep
    app.dependency_overrides[get_current_user]=lambda:uid
    app.dependency_overrides[get_current_user_by_api_key]=lambda:uid
    redis=AsyncMock();redis.get.return_value=None
    from backend.services import chat_execution_context as shared, prompt_builder as prompts
    from tests.test_memory_prompt_selection import cfg
    from dataclasses import replace
    fixture_config = cfg()
    fixture_config = replace(fixture_config, target_fingerprint=target.hex(), target_epoch=1,
        profiles={**fixture_config.profiles,'timeouts_ms':{'rewrite_stage':45000,'commit_prepare_reserve':5000,'reply_call':60000}})
    monkeypatch.setattr(shared,'resolve_active_memory_config',AsyncMock(return_value=fixture_config))
    monkeypatch.setattr(shared,'get_redis',AsyncMock(return_value=redis))
    monkeypatch.setattr(prompts,'get_redis',AsyncMock(return_value=redis))
    monkeypatch.setattr(prompts.PromptBuilder,'_load_step5_system_template_raw',AsyncMock(return_value='fixture system'))
    monkeypatch.setattr(chat,'get_redis',AsyncMock(return_value=redis))
    monkeypatch.setattr(chat,'get_activity_description',AsyncMock(return_value='fixture activity'))
    monkeypatch.setattr(chat.user_short_term_emotion_service,'read_for_prompt',AsyncMock(return_value=None))
    monkeypatch.setattr(chat_service,'check_content',AsyncMock(return_value={'is_safe':True,'reason':''}))
    monkeypatch.setattr(chat,'check_content',AsyncMock(return_value={'is_safe':True,'reason':''}))
    monkeypatch.setattr('backend.config.get_chat_debounce_ms',lambda:1)
    monkeypatch.setattr(chat,'_SSE_CHUNK_DELAY',0)
    from tests.test_chat import _step5_output_for_tests
    model=AsyncMock(side_effect=lambda *a:_step5_output_for_tests())
    build=AsyncMock(return_value='frozen prompt fixture')
    monkeypatch.setattr(chat_memory_pipeline,'build_main_prompt',build)
    monkeypatch.setattr(chat_memory_pipeline,'call_main_model',model)
    polish=AsyncMock(return_value=None);step6=AsyncMock(return_value={"counts": {}, "items": []});post=AsyncMock()
    monkeypatch.setattr(chat,'execute_step5_5',polish);monkeypatch.setattr(chat,'execute_step6',step6)
    monkeypatch.setattr(chat,'_post_bundle_success_tasks',post)
    # Drain the real async effect runners before the MySQL fixture performs its
    # synchronous DROP; a live transaction would otherwise hold metadata locks
    # while the blocked event loop prevents that runner from finishing.
    effect_tasks=set()
    original_effect=chat._run_chat_effect
    async def tracked_effect(*args,**kwargs):
        task=asyncio.current_task();effect_tasks.add(task)
        try:return await original_effect(*args,**kwargs)
        finally:effect_tasks.discard(task)
    monkeypatch.setattr(chat,'_run_chat_effect',tracked_effect)
    try:
        async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
            yield client,uid,mysql_sessions,model,build,polish,step6
        await asyncio.sleep(.05)
        if effect_tasks:
            async with asyncio.timeout(5):await asyncio.gather(*tuple(effect_tasks))
    finally:
        business_epoch.reset(token)

async def status(client,key):return (await client.get('/api/chat/submissions/send/'+life.encode_request_id(key))).json()['data']


async def test_delivered_chat_and_failed_extraction_are_distinct_in_admin(api_case, monkeypatch):
    import httpx
    from backend.routers import chat
    from backend.services import chat_voice_stats, memory_llm_service, memory_router_records, step6_orchestrator as step6
    client, uid, sessions, *_ = api_case
    monkeypatch.setenv("CHAT_VOICE_ENV", "test")
    monkeypatch.setattr(chat, "execute_step6", step6.execute_step6)
    monkeypatch.setattr(step6, "async_session_maker", sessions)
    monkeypatch.setattr(step6, "_RETRY_BACKOFF_SEC", 0)
    monkeypatch.setattr(memory_llm_service, "get_memory_writer", AsyncMock(return_value=object()))
    entered, release = asyncio.Event(), asyncio.Event()

    async def timeout(*args, **kwargs):
        entered.set()
        await release.wait()
        raise httpx.ReadTimeout("provider-private")

    model = AsyncMock(side_effect=timeout)
    monkeypatch.setattr(step6.llm_client, "chat_sync", model)
    try:
        async with asyncio.timeout(6):
            reply = await client.post("/api/chat/send", json={"content": "普通聊天", "client_message_id": "memory"})
            assert reply.status_code == 200
            await entered.wait()
            saved = await status(client, "memory")
            assert saved["processing_state"] == "success"
    finally:
        release.set()
    gid = saved["effective_generation_id"]
    async with asyncio.timeout(5):
        while True:
            async with sessions() as db:
                detail = await memory_router_records.record_detail(db, gid, "observer")
                tasks = {t["kind"]: t for t in detail["effects"]}
                if all(t["state"] not in ("pending", "running") for t in tasks.values()):
                    stats = await chat_voice_stats.report(db, {}, "observer")
                    break
            await asyncio.sleep(.02)
    assert detail["state"] == "success" and tasks["post_success"]["state"] == "done"
    assert tasks["step6"] == dict(kind="step6", state="failed", reason="step6_llm_timeout",
                                  completed_at=None, attempts=1)
    assert stats["parts"]["step6"] == {"failed": 1}
    assert (await status(client, "memory"))["result"] == saved["result"]
    assert model.await_count == 2


async def test_h5_open_same_domain_identity_and_saved_response(api_case):
    client,uid,sessions,model,build,polish,step6=api_case
    h5=await client.post('/api/chat/send',json={'content':'你好','client_message_id':'/空 ID%'})
    assert h5.status_code==200 and h5.headers['content-type'].startswith('text/event-stream')
    import json
    events=[json.loads(line[6:]) for line in h5.text.splitlines() if line.startswith('data: ')]
    assert events[0]['type']=='meta' and events[0]['message_count']==1
    done=events[-1];assert done['type']=='done' and done['messages'][0]['id']>0
    read=await status(client,'/空 ID%')
    assert read['processing_state']=='success' and read['result']['round_id']==done['round_id']
    assert read['request_id']=='/空 ID%' and read['source_messages'][0]['id']>0
    # Cross-channel ID uses exact bytes. HTTP headers cannot carry Unicode;
    # second ASCII identity tests true cross-channel dedupe.
    await client.post('/api/chat/send',json={'content':'same','client_message_id':'cross'})
    replay=await client.post('/api/open/v1/chat/send',json={'content':'same'},headers={'Idempotency-Key':'cross'})
    assert replay.json()['code']==0 and set(replay.json()['data'])=={'messages','emotion','round_id'}
    conflict=await client.post('/api/open/v1/chat/send',json={'content':'different'},headers={'Idempotency-Key':'cross'})
    assert conflict.json()['code']==10109
    assert model.await_count==2
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(ConversationLog).where(ConversationLog.role=='user'))==2
        assert await db.scalar(select(func.count()).select_from(ConversationLog).where(ConversationLog.role=='assistant'))==2

async def test_h5_open_share_bubble_ids_unread_and_receipts(api_case):
    from backend.services.llm_service import MessageItem
    from tests.test_chat import _step5_output_for_tests
    client, _, _, model, *_ = api_case
    output = _step5_output_for_tests()
    output.messages = [MessageItem(type="text", content="同样的文字") for _ in range(2)]
    model.side_effect = None
    model.return_value = output
    open_chat = "/api/open/v1/chat"
    h5 = "/api/chat"

    async def check_counts(n):
        for base in (h5, open_chat):
            assert (await client.get(base+"/unread")).json()["data"]["count"] == n

    async def open_send():
        return (await client.post(open_chat+"/send", json={"content":"你好"},
                                  headers={"Idempotency-Key":"shared-round"})).json()["data"]

    sent = await open_send()
    assert set(sent) == {"messages", "emotion", "round_id"}
    first, second = sent["messages"]
    assert first["id"] != second["id"] and first["is_read"] is second["is_read"] is False
    await check_counts(2)
    for base in (h5, open_chat):
        replies = [r for r in (await client.get(base+"/timeline")).json()["data"]["items"] if r["source"] == "assistant"]
        assert [r["id"] for r in replies] == [first["id"], second["id"]]
        assert [r["is_read"] for r in replies] == [False, False]
    path = "/messages/assistant/{}/read"
    assert (await client.post(open_chat+path.format(second["id"]))).json()["code"] == 0
    await check_counts(1)
    assert (await client.get(h5+"/unread")).json()["data"]["first_unread"]["id"] == first["id"]
    assert (await client.post(h5+path.format(first["id"]))).json()["code"] == 0
    await check_counts(0)
    replay = await open_send()
    assert [m["id"] for m in replay["messages"]] == [first["id"], second["id"]]
    assert all(m["is_read"] for m in replay["messages"])
    await check_counts(0)
    assert model.await_count == 1


async def test_prompt_budget_failure_blocks_model_polish_step6_and_resend_reuses_user(api_case):
    from backend.services.memory_prompt_builder import PromptBudgetExceeded
    client,uid,sessions,model,build,polish,step6=api_case
    build.side_effect=PromptBudgetExceeded()
    response=await client.post('/api/open/v1/chat/send',json={'content':'budget'},headers={'Idempotency-Key':'budget'})
    assert response.json()['code']==10102
    read=await status(client,'budget');assert read['processing_state']=='failed' and read['status_reason']=='prompt_budget_exceeded' and read['can_resend']
    model.assert_not_called();polish.assert_not_called();step6.assert_not_called()
    build.side_effect=None
    resend=await client.post('/api/open/v1/chat/resend',headers={'Idempotency-Key':'retry'})
    assert resend.json()['code']==0
    message = resend.json()['data']['messages'][0]
    assert message['id'] > 0 and message['is_read'] is False
    assert (await client.get('/api/chat/unread')).json()['data']['first_unread']['id'] == message['id']
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(ConversationLog).where(ConversationLog.role=='user'))==1
    assert (await status(client,'budget'))['processing_state']=='success'

async def test_disconnect_only_removes_observer_and_success_survives(api_case):
    from backend.services import chat_service
    from backend.routers.chat import _execute_llm_bundle
    client,uid,sessions,model,build,polish,step6=api_case
    release=asyncio.Event();entered=asyncio.Event()
    async def slow(*args):
        entered.set();await release.wait()
        from tests.test_chat import _step5_output_for_tests
        return _step5_output_for_tests()
    model.side_effect=slow
    async with sessions() as db:a=await chat_service.submit(uid,db,'send','disconnect',_execute_llm_bundle,content='hello')
    await asyncio.wait_for(entered.wait(),3)
    async def observer():return await chat_service.await_bundle_payload(a.generation_id,uid)
    first=asyncio.create_task(observer());second=asyncio.create_task(observer())
    await asyncio.sleep(.02);first.cancel()
    with pytest.raises(asyncio.CancelledError):await first
    assert (await status(client,'disconnect'))['processing_state']=='pending'
    release.set();payload=await asyncio.wait_for(second,4)
    assert payload['error'] is False
    assert (await status(client,'disconnect'))['processing_state']=='success'
    inbox=(await client.get('/api/chat/unread')).json()['data']
    assert inbox['count']==1 and inbox['first_unread']['id']==payload['result']['messages'][0]['id']
    model.assert_awaited_once()

async def test_get_invalid_identity_and_no_id_compatibility(api_case):
    client,uid,sessions,model,build,polish,step6=api_case
    assert (await client.get('/api/chat/submissions/send/not-encoded')).status_code==422
    assert (await client.get('/api/open/v1/chat/submissions/other/b64.')).status_code==422
    assert (await status(client,'missing'))['admission_state']=='not_found'
    result=await client.post('/api/open/v1/chat/send',json={'content':'legacy client'})
    assert result.json()['code']==0
    from backend.models.chat_lifecycle import ChatSubmission
    async with sessions() as db:
        sub=await db.scalar(select(ChatSubmission))
        assert sub.client_key_present is False

async def test_new_input_during_output_safety_prevents_old_commit(api_case,monkeypatch):
    from backend.routers import chat
    from backend.services import chat_service
    client,uid,sessions,model,build,polish,step6=api_case
    entered=asyncio.Event();release=asyncio.Event();calls=0
    async def safety(messages):
        nonlocal calls
        calls+=1
        if calls==1:entered.set();await release.wait()
        return True,''
    monkeypatch.setattr(chat,'_check_messages_safety',safety)
    async with sessions() as db:a=await chat_service.submit(uid,db,'send','old',chat._execute_llm_bundle,content='old')
    await asyncio.wait_for(entered.wait(),3)
    async with sessions() as db:b=await chat_service.submit(uid,db,'send','new',chat._execute_llm_bundle,content='new')
    release.set()
    payload=await asyncio.wait_for(chat_service.await_bundle_payload(b.generation_id,uid),4)
    assert payload['error'] is False
    async with sessions() as db:
        assert (await db.get(ChatGeneration,a.generation_id)).state=='superseded'
        assert await db.scalar(select(func.count()).select_from(ConversationLog).where(ConversationLog.role=='assistant'))==1
    assert (await status(client,'old'))['effective_generation_id']==b.generation_id

@pytest.mark.parametrize('count',[1,3])
async def test_sse_multibubble_compatibility(api_case,count):
    import json
    from tests.test_chat import _step5_output_for_tests
    client,uid,sessions,model,build,polish,step6=api_case
    from backend.services.llm_service import MessageItem
    out=_step5_output_for_tests();out.messages=[MessageItem(type='text',content='气泡'+str(i)) for i in range(count)];out.emotion.label='开心'
    model.side_effect=None;model.return_value=out
    response=await client.post('/api/chat/send',json={'content':'bubble','client_message_id':'bubbles'})
    events=[json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
    assert events[0]['type']=='meta' and events[0]['message_count']==count
    deltas=[e for e in events if e['type']=='delta']
    assert {e['message_index'] for e in deltas}==set(range(count))
    assert [e['message_index'] for e in deltas]==sorted(e['message_index'] for e in deltas)
    assert [''.join(e['content'] for e in deltas if e['message_index']==i) for i in range(count)]==['气泡'+str(i) for i in range(count)]
    assert events[-1]['emotion']['label']=='开心'
    assert events[-1]['type']=='done' and [m['content'] for m in events[-1]['messages']]==['气泡'+str(i) for i in range(count)]

async def test_unread_mysql_concurrent_receipts_and_live_timeline(api_case):
    import json
    from backend.models.agent_message import AgentMessage
    from backend.services.timeline_seq_service import allocate_sort_seq
    client,uid,sessions,*_=api_case
    await client.post('/api/chat/send',json={'content':'稍后回来','client_message_id':'unread'})
    saved=(await status(client,'unread'))['result']['messages'][0]
    assert saved['is_read'] is False
    async with sessions.begin() as db:
        seq,=await allocate_sort_seq(uid,1,db)
        agent=AgentMessage(user_id=uid,sort_seq=seq,content='小梦主动来信',trigger_type='P1',action_score=1)
        db.add(agent)
    summary=(await client.get('/api/chat/unread')).json()['data']
    assert summary=={'count':2,'first_unread':{'source':'assistant','id':saved['id'],'sort_seq':saved['sort_seq']},
                     'latest_unread':{'source':'agent','id':agent.id,'sort_seq':str(seq)}}
    timeline=(await client.get('/api/chat/timeline',params={'after':saved['sort_seq']})).json()['data']
    assert [(item['source'],item['is_read']) for item in timeline['items']]==[('agent',False)]
    path=f'/api/chat/messages/assistant/{saved["id"]}/read'
    responses=await asyncio.gather(client.post(path),client.post(path))
    assert all(r.json()['code']==0 for r in responses)
    assert (await status(client,'unread'))['result']['messages'][0]['is_read'] is True
    remaining=(await client.get('/api/chat/unread')).json()['data']
    assert remaining['count']==1 and remaining['first_unread']==summary['latest_unread']
    replay=await client.post('/api/chat/send',json={'content':'稍后回来','client_message_id':'unread'})
    events=[json.loads(line[6:]) for line in replay.text.splitlines() if line.startswith('data: ')]
    assert next(e['completed_message'] for e in events if 'completed_message' in e)['is_read'] is True
    assert events[-1]['messages'][0]['is_read'] is True
    assert (await client.get('/api/chat/unread')).json()['data']==remaining

async def test_queue_limit_and_resend_eligibility_use_original_codes(api_case):
    from backend.models.chat_lifecycle import ChatGeneration
    client,uid,sessions,model,build,polish,step6=api_case
    # Persistence only: simulate process loss before local dispatcher registration.
    for i in range(5):
        async with sessions() as db:await life.admit(db,uid,'send',str(i),content='pending')
    full=await client.post('/api/chat/send',json={'content':'sixth'})
    assert full.json()['code']==10104
    resend=await client.post('/api/chat/resend',json={})
    assert resend.json()['code']==10107
    model.assert_not_called()

async def test_model_failure_and_output_safety_preserve_failure_semantics(api_case,monkeypatch):
    client,uid,sessions,model,build,polish,step6=api_case
    model.side_effect=RuntimeError('model_down')
    response=await client.post('/api/open/v1/chat/send',json={'content':'failure'},headers={'Idempotency-Key':'failed'})
    assert response.json()['code']==10102
    assert (await status(client,'failed'))['processing_state']=='failed'
    model.side_effect=None
    from tests.test_chat import _step5_output_for_tests
    model.return_value=_step5_output_for_tests()
    from backend.routers import chat
    monkeypatch.setattr(chat,'_check_messages_safety',AsyncMock(return_value=(False,'unsafe')))
    response=await client.post('/api/open/v1/chat/resend',headers={'Idempotency-Key':'blocked'})
    assert response.json()['code']==10101
    read=await status(client,'failed');assert read['status_reason']=='content_blocked' and not read['can_resend']
    polish.assert_not_called();step6.assert_not_called()
    async with sessions() as db:assert await db.scalar(select(func.count()).select_from(ConversationLog).where(ConversationLog.role=='assistant'))==0

@pytest.mark.parametrize('role,allowed',[('super_admin',True),('ops_admin',True),('observer',True),('ai_trainer',False),('tech_ops',False)])
async def test_admin_projection_roles_pagination_compound_identity_and_no_write(api_case,role,allowed):
    from backend.routers.admin.users import router
    from backend.models.admin_user import AdminUser
    from backend.models.agent_message import AgentMessage
    from backend.utils.admin_auth import create_admin_token
    from backend.models.chat_lifecycle import ChatSubmission,ChatMessageState
    client,uid,sessions,model,build,polish,step6=api_case
    client._transport.app.include_router(router,prefix="/api/admin")
    async with sessions() as db:
        admin=AdminUser(username='admin-'+role,password_hash='unused',role=role,is_active=True,is_locked=False,token_version=1)
        db.add(admin);await db.commit();aid=admin.id
    for key in ['a','b']:
        async with sessions() as db:await life.admit(db,uid,'send',key,content=key)
    async with sessions() as db:
        # Distinct table, intentionally identical numeric identity.
        user=await db.scalar(select(ConversationLog).order_by(ConversationLog.id))
        db.add(AgentMessage(id=user.id,user_id=uid,content='agent fixture',sort_seq=100,trigger_type='P0',action_score=0,is_read=False));await db.commit()
        before=[tuple(r) for r in (await db.execute(select(ChatGeneration.generation_id,ChatGeneration.state,ChatGeneration.state_revision))).all()]
    headers={'Authorization':'Bearer '+create_admin_token(aid,role,1)}
    for target in [uid,uid+100000]:
        response=await client.get(f'/api/admin/users/{target}/conversations',headers=headers)
        if not allowed:assert response.status_code==403
        elif target==uid:
            payload=response.json()['data'];assert payload['total']==3 and len(payload['list'])==3
            user_rows=[r for r in payload['list'] if r['role']=='user']
            assert all(r['processing_state']=='pending' and r['state_origin']=='lifecycle' and isinstance(r['state_revision'],str) for r in user_rows)
            assert 'processing_state' not in next(r for r in payload['list'] if r['message_source']=='agent')
    if allowed:
        page=await client.get(f'/api/admin/users/{uid}/conversations?page=2&page_size=1',headers=headers)
        assert page.json()['data']['total']==3 and len(page.json()['data']['list'])==1
        invalid=await client.get(f'/api/admin/users/{uid}/conversations',headers={'Authorization':'Bearer '+create_admin_token(aid,role,0)})
        assert invalid.status_code==401
    async with sessions() as db:
        after=[tuple(r) for r in (await db.execute(select(ChatGeneration.generation_id,ChatGeneration.state,ChatGeneration.state_revision))).all()]
        assert before==after

@pytest.mark.parametrize('search', [False, True])
async def test_live_entry_real_prompt_guard_transactions_under_active_runtime_fence(api_case,monkeypatch,search):
    """Do not mock SQL guard or Prompt selection: catches nested fence self-deadlocks."""
    from dataclasses import replace
    import json,time,httpx
    from tests.test_memory_prompt_selection import cfg,Counter,routes
    from backend.services import chat_memory_pipeline as pipe
    from backend.services.memory_model_handoff import GuardedModelClient
    from backend.services.memory_bm25 import get_encoder
    from backend.services.memory_effective_config import _request_profiles
    from backend.models.memory_control import MemoryUseClaim
    from backend.services.memory_retrieval_pipeline import RetrievalResult
    client,uid,sessions,model,build,polish,step6=api_case
    conf=replace(cfg(),target_fingerprint=(b'c'*32).hex(),target_epoch=1)
    conf=replace(conf,profiles=_request_profiles(conf.reply_model,get_encoder(),"test"))
    monkeypatch.setattr('backend.services.chat_execution_context.resolve_active_memory_config',AsyncMock(return_value=conf))
    counter=Counter();monkeypatch.setattr(pipe.OfficialTextCounter,'from_config',lambda *a,**k:counter)
    captured=[]
    async def retrieval(**kw):
        assert kw['config'].config_snapshot_id == conf.config_snapshot_id
        assert kw['config'].reply_model == conf.reply_model and kw['config'].reply_settings.version == 1
        assert time.monotonic()<kw['original_deadline']<time.monotonic()+181
        captured.append(kw)
        return RetrievalResult(conf.config_snapshot_id,None,routes(),0,0)
    monkeypatch.setattr(pipe,'execute_memory_retrieval',retrieval)
    from backend.models.admin_config import AdminConfig
    async with sessions() as db:
        saved = json.dumps(dict(content='system fixture', thinking_enabled=True, reasoning_effort='low',
                                web_search_enabled=True)) if search else 'system fixture'
        db.add(AdminConfig(config_key='step5_system_prompt', config_value=saved,
                           version=1, is_active=True, is_draft=False))
        await db.commit()
    monkeypatch.setattr(pipe.PromptBuilder,'_get_persona_from_cache',AsyncMock(return_value='persona fixture'))
    class Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self,request):
            assert 85 < request.extensions["timeout"]["read"] <= 90
            async with sessions() as db:
                claims=list((await db.scalars(select(MemoryUseClaim))).all())
                assert len(claims)==1 and claims[0].state=='dispatching'
                trace = await db.scalar(select(ChatGeneration.memory_router_trace).where(ChatGeneration.user_id==uid))
                assert trace["step5_at_claim"]["fact_check_enabled"] is False
            await request.extensions['trace']('http11.send_request_body.complete',{})
            from tests.test_chat import _step5_output_for_tests
            body = json.loads(request.content)
            assert body['model'] == conf.reply_model and body['thinking'] == {'type': 'enabled' if search else 'disabled'}
            assert body.get('reasoning_effort') == ('low' if search else None)
            if search:
                assert body['web_search_options'] == {}
            else:
                assert 'web_search_options' not in body
            assert 'system fixture' in body['messages'][0]['content']
            assert "voice_request" in body["messages"][0]["content"]
            assert "当前渠道仅支持文字" in body["messages"][0]["content"]
            output = {**_step5_output_for_tests().model_dump(), "voice_request":"auto",
                      "reply_mode":"text", "listening_state_action":"keep"}
            return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(output)}}]})
    monkeypatch.setattr(pipe,'GuardedModelClient',lambda endpoint,model,credential,**opts:GuardedModelClient(endpoint,model,credential,transport=Transport(),**opts))
    monkeypatch.setattr(pipe,'build_main_prompt',real_build_main_prompt)
    monkeypatch.setattr(pipe,'call_main_model',real_call_main_model)
    monkeypatch.setattr('backend.services.step5_5_service.admin_config_service.get_active_config',
                        AsyncMock(return_value=False))
    async with asyncio.timeout(8):
        response=await client.post('/api/open/v1/chat/send',json={'content':'real guarded SQL'},headers={'Idempotency-Key':'guard'})
    assert response.json()['code']==0 and len(captured)==1
    async with sessions() as db:
        claims=list((await db.scalars(select(MemoryUseClaim))).all())
        assert len(claims)==1 and claims[0].state=='handed_off'
    await counter._client.aclose()

async def test_export_authoritative_status_fixtures_for_following_steps(api_case,tmp_path,monkeypatch):
    import json
    from pathlib import Path
    from tests.test_chat_lifecycle_mysql import ready,set_deadline
    client,uid,sessions,model,build,polish,step6=api_case
    await client.post('/api/chat/send',json={'content':'fixture success','client_message_id':'fixture-success'})
    examples={'success':await status(client,'fixture-success'),'not_found':await status(client,'never-sent')}
    async with sessions() as db:a=await life.admit(db,uid,'send','fixture-pending',content='fixture pending')
    examples['pending']=await status(client,'fixture-pending')
    h=await ready(sessions,uid,a.generation_id);await life.fail(h,'prompt_budget_exceeded',sessions=sessions)
    examples['budget_failed']=await status(client,'fixture-pending')
    # A terminal failure stays failed. Only a still-running group is handed over to a new generation.
    async with sessions() as db:fresh=await life.admit(db,uid,'send','fixture-new',content='fixture new')
    examples['closed_failure']=await status(client,'fixture-pending')
    assert examples['closed_failure']['processing_state']=='failed' and not examples['closed_failure']['can_resend']
    assert examples['closed_failure']['effective_generation_id']==a.generation_id
    async with sessions() as db:b=await life.admit(db,uid,'send','fixture-handover',content='fixture handover')
    examples['superseded_with_handover']=await status(client,'fixture-new')
    assert examples['superseded_with_handover']['accepted_generation_id']==fresh.generation_id
    assert examples['superseded_with_handover']['effective_generation_id']==b.generation_id
    await set_deadline(sessions,b.generation_id,-1)
    examples['deadline_unverified']=await status(client,'fixture-handover')
    await life.reconcile(uid,b.generation_id,sessions=sessions)
    examples['deadline_failed']=await status(client,'fixture-handover')
    async with sessions() as db:c=await life.admit(db,uid,'send','fixture-unknown',content='fixture unknown')
    h=await ready(sessions,uid,c.generation_id);await life.prepare_commit(h,str(uuid.uuid4()),sessions=sessions)
    examples['commit_unknown']=await status(client,'fixture-unknown')
    async with sessions() as db:
        us=await life.lock_user(db,uid);gen=await life.locked_generation(db,uid,c.generation_id)
        await life._terminal(db,us,gen,'superseded','generation_superseded',await life.db_now(db));await db.commit()
    examples['superseded_without_handover']=await status(client,'fixture-unknown')
    other=await seed(sessions)
    async with sessions() as db:
        row=ConversationLog(user_id=other,role='user',sort_seq=1,content='legacy fixture',delivery_status='delivered');db.add(row);await db.commit();mid=row.id
    async with sessions() as db:
        examples['legacy']=(await life.project_chat_message_states(other,[('conversation',mid)],db))[('conversation',mid)]
        monkeypatch.setattr(db,'execute',AsyncMock(side_effect=ConnectionError('fixture')))
        examples['read_failed']=await life.read_status(db,uid,'send','fixture-success')
    output=Path(os.getenv('CHAT_TEST_EVIDENCE_DIR',str(tmp_path)));output.mkdir(parents=True,exist_ok=True)
    (output/'014-status-fixtures.json').write_text(json.dumps(examples,ensure_ascii=False,indent=2))
    assert examples['success']['processing_state']=='success'
    assert examples['commit_unknown']['processing_state']=='unverified' and not examples['commit_unknown']['can_resend']
    assert int(examples['pending']['state_revision'])<int(examples['budget_failed']['state_revision'])<int(examples['superseded_with_handover']['state_revision'])

async def test_only_confirmed_new_admission_reopens_scanner_without_old_budget_reset(api_case,monkeypatch):
    from backend.services import chat_service,chat_lifecycle_runtime as runtime
    from backend.models.chat_lifecycle import ChatSubmission
    client,uid,sessions,model,build,polish,step6=api_case
    async with sessions() as db:old=await life.admit(db,uid,'send','already-accepted',content='old')
    async with sessions() as db:
        old_deadline=(await db.get(ChatGeneration,old.generation_id)).deadline_at
    monkeypatch.setattr(runtime,'_failure_alerted',True)
    monkeypatch.setattr(runtime,'_failure_since',datetime.utcnow()-timedelta(seconds=61))
    monkeypatch.setattr(runtime,'_exhausted',{old.generation_id})
    # Reads and known duplicate submissions are not health/new-admission events.
    await status(client,'already-accepted')
    async with sessions() as db:
        repeated=await chat_service.submit(uid,db,'send','already-accepted',AsyncMock(),content='old')
    assert repeated.repeated and runtime._failure_alerted
    from backend.services import timeline_seq_service
    original=timeline_seq_service.allocate_sort_seq
    async def broken(*args,**kw):raise RuntimeError('controlled_save_failure')
    monkeypatch.setattr(timeline_seq_service,'allocate_sort_seq',broken)
    async with sessions() as db:
        with pytest.raises(RuntimeError):await chat_service.submit(uid,db,'send','not-committed',AsyncMock(),content='new')
    assert runtime._failure_alerted
    monkeypatch.setattr(timeline_seq_service,'allocate_sort_seq',original)
    received=[];done=asyncio.Event()
    async def worker(user_id,generation_id):received.append(generation_id);done.set()
    # Suppress the local wakeup to simulate process exit before registration.
    original_dispatch=runtime.dispatch
    monkeypatch.setattr(runtime,'dispatch',lambda *a,**k:None)
    async with sessions() as db:new=await chat_service.submit(uid,db,'send','new-committed',worker,content='new')
    assert not runtime._failure_alerted and old.generation_id in runtime._exhausted
    monkeypatch.setattr(runtime,'dispatch',original_dispatch)
    await asyncio.sleep(.01)
    await runtime.scan_once(worker,sessions=sessions)
    await asyncio.wait_for(done.wait(),3)
    assert received==[new.generation_id]
    async with sessions() as db:assert (await db.get(ChatGeneration,old.generation_id)).deadline_at==old_deadline

async def test_acknowledged_success_postread_outage_keeps_worker_effects_once(api_case,monkeypatch):
    from backend.routers import chat
    client,uid,sessions,model,build,polish,step6=api_case
    original_commit=life.commit_success
    probes=0
    async def commit_with_postread_outage(*args,**kwargs):
        opened=0
        def commit_sessions():
            nonlocal opened,probes
            opened+=1
            if opened==3:
                probes+=1
                raise ConnectionError('controlled_optional_observation_outage')
            return sessions()
        return await original_commit(*args,**kwargs,sessions=commit_sessions)
    monkeypatch.setattr(life,'commit_success',commit_with_postread_outage)
    response=await client.post('/api/open/v1/chat/send',json={'content':'acknowledged'},headers={'Idempotency-Key':'ack'})
    assert response.json()['code']==0 and probes==0  # confirmed ACK opens no optional observation session
    for _ in range(100):
        async with sessions() as db:
            effects=list((await db.execute(select(ChatLifecycleEffect))).scalars())
            if len(effects)==2 and all(e.state=='done' for e in effects):break
        await asyncio.sleep(.02)
    assert {e.effect_kind for e in effects}=={'step6','post_success'}
    assert all(e.state=='done' and e.attempts==1 for e in effects)
    step6.assert_awaited_once();chat._post_bundle_success_tasks.assert_awaited_once()
    read=await status(client,'ack');gid=read['effective_generation_id']
    for _ in range(2):assert await life.reconcile(uid,gid,sessions=sessions)=='success'
    replay=await client.post('/api/open/v1/chat/send',json={'content':'acknowledged'},headers={'Idempotency-Key':'ack'})
    assert replay.json()['data']==response.json()['data']
    await chat._execute_llm_bundle(uid,gid)
    step6.assert_awaited_once();chat._post_bundle_success_tasks.assert_awaited_once();model.assert_awaited_once()
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(ConversationLog).where(ConversationLog.role=='assistant'))==1
        assert all(e.attempts==1 for e in (await db.execute(select(ChatLifecycleEffect))).scalars())

@pytest.mark.parametrize('window',['observation','ack_cleanup','unknown_cleanup','unknown_observation'])
async def test_acknowledged_success_observation_crossing_original_deadline_keeps_effects(api_case,monkeypatch,window):
    """Original review counterexample plus cleanup/unknown-ACK cancellation boundaries."""
    from backend.routers import chat
    client,uid,sessions,model,build,polish,step6=api_case
    original_admit=life.admit
    async def short_remaining_admit(*args,**kwargs):
        accepted=await original_admit(*args,**kwargs)
        async with sessions() as db:
            gen=await db.get(ChatGeneration,accepted.generation_id)
            gen.deadline_at=await life.db_now(db)+timedelta(seconds=1)
            gen.accepted_at=gen.deadline_at-timedelta(seconds=180)
            gen.reconcile_until=gen.deadline_at+timedelta(seconds=60)
            await db.commit()
        return accepted
    monkeypatch.setattr(life,'admit',short_remaining_admit)
    original_commit=life.commit_success
    workers=[];notified=[];opened=[];blocked=asyncio.Event()
    class BoundarySession:
        def __init__(self,index):self.index=index;self.inner=sessions()
        async def __aenter__(self):
            if window=='observation' and self.index==3:
                blocked.set();await asyncio.sleep(2)
            db=await self.inner.__aenter__()
            commit=db.commit
            if window.startswith('unknown') and self.index==2:
                async def lost_ack():
                    await commit()
                    raise ConnectionError('controlled_real_commit_ack_lost')
                db.commit=lost_ack
            elif window=='unknown_observation' and self.index==3:
                async def slow_metadata():
                    blocked.set();await asyncio.sleep(2);await commit()
                db.commit=slow_metadata
            return db
        async def __aexit__(self,*args):
            try:
                if (window=='ack_cleanup' and self.index==2) or (window=='unknown_cleanup' and self.index==3):
                    blocked.set();await asyncio.sleep(2)
            finally:result=await self.inner.__aexit__(*args)
            return result
    async def commit_with_boundary(*args,**kwargs):
        workers.append(asyncio.current_task())
        callback=kwargs['on_success']
        def register():
            notified.append(True);callback()
        kwargs['on_success']=register
        def commit_sessions():
            index=len(opened)+1;opened.append(index);return BoundarySession(index)
        return await original_commit(*args,**kwargs,sessions=commit_sessions)
    monkeypatch.setattr(life,'commit_success',commit_with_boundary)
    response=await client.post('/api/open/v1/chat/send',json={'content':'deadline observation'},headers={'Idempotency-Key':'observe'})
    assert response.json()['code']==0
    if window=='observation':
        assert opened==[1,2] and not blocked.is_set()  # the optional third session is no longer entered
    else:await asyncio.wait_for(blocked.wait(),3)
    assert notified==[True]  # registered synchronously, before any blocked cleanup/metadata await
    await asyncio.wait_for(asyncio.shield(workers[0]),3)
    for _ in range(100):
        async with sessions() as db:
            effects=list((await db.scalars(select(ChatLifecycleEffect))).all())
            if len(effects)==2 and all(e.state=='done' for e in effects):break
        await asyncio.sleep(.02)
    async with sessions() as db:
        gen=await db.scalar(select(ChatGeneration))
        assert gen.state=='success' and gen.decision_at<gen.deadline_at
        assert await db.scalar(select(func.count()).select_from(ConversationLog).where(ConversationLog.role=='assistant'))==1
    assert len(effects)==2 and all(e.state=='done' and e.attempts==1 for e in effects)
    step6.assert_awaited_once();chat._post_bundle_success_tasks.assert_awaited_once()

async def test_unknown_ack_without_durable_success_never_registers_effects(api_case,monkeypatch):
    client,uid,sessions,model,build,polish,step6=api_case
    from backend.routers import chat
    original=life.commit_success;notified=[]
    async def aborted_commit(*args,**kwargs):
        opened=0;callback=kwargs['on_success']
        def register():notified.append(True);callback()
        kwargs['on_success']=register
        def commit_sessions():
            nonlocal opened
            opened+=1;db=sessions()
            if opened==2:
                async def fail_commit():
                    await db.rollback()
                    raise ConnectionError('controlled_commit_not_durable')
                db.commit=fail_commit
            return db
        return await original(*args,**kwargs,sessions=commit_sessions)
    monkeypatch.setattr(life,'commit_success',aborted_commit)
    response=await client.post('/api/open/v1/chat/send',json={'content':'rolled back'},headers={'Idempotency-Key':'not-durable'})
    assert response.json()['code']==10102 and notified==[]
    step6.assert_not_called();chat._post_bundle_success_tasks.assert_not_called()
    async with sessions() as db:
        assert (await db.scalar(select(ChatGeneration))).state=='failed'
        assert await db.scalar(select(func.count()).select_from(ConversationLog).where(ConversationLog.role=='assistant'))==0
        assert await db.scalar(select(func.count()).select_from(ChatLifecycleEffect))==0
