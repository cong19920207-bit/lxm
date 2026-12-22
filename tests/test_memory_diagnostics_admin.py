"""STEP017 contracts: real HTTP/SQL state; provider substitutions are explicit."""
import importlib.util
import pytest


def test_diagnostic_model_and_router_exist():
    assert importlib.util.find_spec('backend.models.memory_diagnostic') is not None
    assert importlib.util.find_spec('backend.routers.admin.memory_diagnostics') is not None


def test_maintenance_router_exists():
    assert importlib.util.find_spec('backend.routers.admin.memory_index_maintenance') is not None

from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import AsyncMock
import httpx
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy import select
from fastapi import FastAPI
from backend.database import Base
from backend.utils.admin_auth import get_current_admin
from backend.services.memory_config_publication import get_or_create_publish_id

@pytest_asyncio.fixture
async def sessions(tmp_path):
    import backend.models
    from backend.models.memory_diagnostic import MemoryDiagnosticRun
    from backend.models.memory_control import MemoryRuntimeFence
    from backend.models.user import User
    engine=create_async_engine('sqlite+aiosqlite:///'+str(tmp_path/'diagnostic.sqlite'))
    async with engine.begin() as conn: await conn.run_sync(Base.metadata.create_all)
    sf=async_sessionmaker(engine,expire_on_commit=False)
    async with sf() as db:
        db.add(User(id=917,username='diagnostic-test',password_hash='fixture'))
        db.add(User(id=918,username='diagnostic-test2',password_hash='fixture'))
        db.add(MemoryRuntimeFence(environment_id='isolated:diag',target_epoch=1,target_fingerprint=b'x'*32,mode='active'))
        await db.commit()
    yield sf
    await engine.dispose()

@pytest_asyncio.fixture
async def api(sessions,monkeypatch):
    from backend.routers.admin import memory_diagnostics as router
    from backend.services.memory_diagnostic_service import DiagnosticService
    jobs=[]
    service=DiagnosticService(sessions,'isolated:diag')
    monkeypatch.setattr(router,'get_service',lambda: service)
    monkeypatch.setattr(service,'schedule',lambda run_id: jobs.append(run_id))
    app=FastAPI();app.include_router(router.router,prefix='/api/admin')
    actor=SimpleNamespace(id=1,username='fixture',role='ai_trainer')
    app.dependency_overrides[get_current_admin]=lambda:actor
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://fixture') as client:
        yield client,service,jobs,actor


def body(**changes):
    return dict(request_id=get_or_create_publish_id(),user_id=917,source='main',input='记得我喝什么吗') | changes


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["main", "openapi", "step8"])
async def test_budget_block_persists_effective_version_and_limit(api, source, monkeypatch):
    from dataclasses import replace
    from backend.services import memory_diagnostic_pipeline as pipeline, step8_memory_pipeline as step8
    from tests.test_chat_execution_context import synthetic_context
    from tests.test_memory_prompt_selection import Counter

    client, service, _, _ = api
    raw = synthetic_context(persona=3)
    config = replace(raw.config, versions={"prompt_token_config": {"version": 7, "source": "database"}})
    monkeypatch.setattr(pipeline, "read_raw_chat_context", AsyncMock(return_value=replace(raw, config=config)))
    monkeypatch.setattr(step8.OfficialTextCounter, "from_config", lambda *args, **kwargs: Counter())
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", service.environment_id)
    monkeypatch.setattr(step8, "async_session_maker", service.sessions)
    monkeypatch.setattr(step8, "resolve_active_memory_config", AsyncMock(return_value=config))
    monkeypatch.setattr(pipeline, "load_context", AsyncMock(return_value=dict(
        bundled="合成", rewrite_input="合成", persona_text="人设", round_context={}, recent_conversations=[],
        relationship_info=None, emotion_context=None)))
    monkeypatch.setattr(step8, "execute_memory_retrieval", AsyncMock(return_value={}))
    monkeypatch.setattr(step8.PromptBuilder, "_load_step5_system_template_raw", AsyncMock(return_value="系统"))
    monkeypatch.setattr(step8.PromptBuilder, "_get_persona_from_cache", AsyncMock(return_value="人设"))
    monkeypatch.setattr(step8.PromptBuilder, "_build_time_prompt", AsyncMock(return_value=""))

    path = "/api/admin/memory-diagnostics"
    admission = (await client.post(path, json=body(source=source))).json()
    execution_id = admission["data"]["execution_id"]
    await service.run(execution_id)
    detail = (await client.get(f"{path}/{execution_id}")).json()["data"]
    assert (detail["execution_state"], detail["history_state"]) == ("budget_blocked", "saved")
    measurement = detail["selection_result"]["counter"]
    assert measurement["module"] == "persona" and measurement["module_tokens"] > measurement["module_limit"] == 3
    versions = detail["frozen_versions"]
    assert versions["versions"]["prompt_token_config"] == {"version": 7, "source": "database"}
    assert versions["prompt"]["persona"] == 3 and versions["selected_router"]["choice"] == "active"
    assert detail["context_sources"]["effective_max_total"] == config.prompt["max_total"]
    assert detail["metrics"]["reply_calls"] == 0

@pytest.mark.asyncio
async def test_admission_replay_conflict_and_lost_receipt_are_durable(api):
    client,service,jobs,actor=api
    payload=body()
    first=(await client.post('/api/admin/memory-diagnostics',json=payload)).json()
    assert first['code']==0
    execution=first['data']['execution_id']
    second=(await client.post('/api/admin/memory-diagnostics',json=payload)).json()
    assert second['data']['execution_id']==execution and jobs==[execution]
    conflict=(await client.post('/api/admin/memory-diagnostics',json={**payload,'input':'changed'})).json()
    assert conflict['code']==20121
    found=(await client.get('/api/admin/memory-diagnostics',params={'request_id':payload['request_id']})).json()['data']
    assert found['total']==1 and found['list'][0]['id']==execution
    refused=(await client.delete('/api/admin/memory-diagnostics/'+execution)).json()
    assert refused['code']==20126
    assert (await client.post('/api/admin/memory-diagnostics',json=body())).json()['code']==20124
    actor.id=2
    assert (await client.get('/api/admin/memory-diagnostics',params={'request_id':payload['request_id']})).json()['data']['total']==0

@pytest.mark.asyncio
async def test_execution_and_snapshot_failure_are_independent(api,monkeypatch):
    client,service,jobs,actor=api
    payload=body();r=(await client.post('/api/admin/memory-diagnostics',json=payload)).json()['data']
    result={'execution_state':'completed','frozen_versions':{'v':1},'context_sources':{'source':'main'},
        'candidate_snapshots':[],'selection_result':{'selected':[]},'metrics':{}}
    monkeypatch.setattr(service,'execute',AsyncMock(return_value=result))
    monkeypatch.setattr(service,'save_snapshot',AsyncMock(side_effect=RuntimeError('sk-test-config-only-secret')))
    await service.run(r['id'])
    detail=(await client.get('/api/admin/memory-diagnostics/'+r['id'])).json()['data']
    assert detail['execution_state']=='completed' and detail['history_state']=='failed'
    assert detail['snapshot_available'] is False and detail['can_delete'] is True
    assert 'sk-test-config-only-secret' not in str(detail)

@pytest.mark.asyncio
async def test_candidates_are_stably_paginated_and_manual_delete_is_tombstone(api,monkeypatch):
    client,service,jobs,actor=api
    r=(await client.post('/api/admin/memory-diagnostics',json=body())).json()['data']
    candidates=[{'id':f'user:{i}','route':'user','ordinal':i,'doc_id':str(i),'value':'<script>literal</script>'} for i in range(203)]
    monkeypatch.setattr(service,'execute',AsyncMock(return_value={'execution_state':'completed','frozen_versions':{},'context_sources':{},
        'candidate_snapshots':candidates,'selection_result':{'selected':[]},'metrics':{}}))
    await service.run(r['id'])
    for size in (1,20,100):
        items=[]
        for page in range(1,205//size+3):
            data=(await client.get('/api/admin/memory-diagnostics/'+r['id'],params={'section':'candidates','page':page,'page_size':size})).json()['data']
            assert data['total']==203 and len(data['list'])<=size
            items+=data['list']
        assert [x['id'] for x in items]==[x['id'] for x in candidates]
    assert (await client.delete('/api/admin/memory-diagnostics/'+r['id'])).json()['code']==0
    from backend.models.memory_diagnostic import MemoryDiagnosticRun
    async with service.sessions() as db:
        row=await db.get(MemoryDiagnosticRun,r['id'])
        assert row.history_state=='deleted' and row.candidate_snapshots is None and row.input_text is None
        assert row.tombstone_until is not None and row.request_digest

@pytest.mark.asyncio
@pytest.mark.parametrize('role,read,write',[('super_admin',200,200),('ai_trainer',200,200),('observer',200,403),('ops_admin',403,403),('tech_ops',403,403)])
async def test_five_role_diagnostic_matrix(api,role,read,write):
    client,service,jobs,actor=api;actor.role=role
    assert (await client.get('/api/admin/memory-diagnostics')).status_code==read
    assert (await client.post('/api/admin/memory-diagnostics',json=body())).status_code==write

@pytest.mark.asyncio
@pytest.mark.parametrize('payload',[{'source':'voice'},{'source':'step8','input':'x'*201},{'input':' '},{'user_id':0},{'request_id':str(uuid4())}])
async def test_invalid_body_has_no_admission(api,payload):
    client,service,jobs,actor=api
    assert (await client.post('/api/admin/memory-diagnostics',json={**body(),**payload})).status_code==422
    assert jobs==[]

@pytest.mark.asyncio
async def test_recovery_is_not_get_and_never_releases_unknown_remote_owner(api):
    client,service,jobs,actor=api
    r=(await client.post('/api/admin/memory-diagnostics',json=body())).json()['data']
    from backend.models.memory_diagnostic import MemoryDiagnosticRun
    async with service.sessions() as db:
        row=await db.get(MemoryDiagnosticRun,r['id']);row.execution_state='running';row.lease_owner=str(uuid4())
        row.deadline_at=datetime.utcnow()-timedelta(seconds=40);row.persist_deadline_at=datetime.utcnow()-timedelta(seconds=10)
        await db.commit()
    before=(await client.get('/api/admin/memory-diagnostics/'+r['id'])).json()['data']
    assert before['execution_state']=='running'
    await service.recover()
    after=(await client.get('/api/admin/memory-diagnostics/'+r['id'])).json()['data']
    assert after['execution_state']=='manual_required' and after['can_delete'] is False
    assert (await client.post('/api/admin/memory-diagnostics',json=body())).json()['code']==20124

@pytest.mark.asyncio
async def test_delete_eligibility_includes_unresolved_use_protection(api,monkeypatch):
    client,service,jobs,actor=api
    request=body()
    r=(await client.post('/api/admin/memory-diagnostics',json=request)).json()['data']
    from backend.models.memory_diagnostic import MemoryDiagnosticRun
    from backend.models.memory_control import MemoryUseClaim
    async with service.sessions() as db:
        row=await db.get(MemoryDiagnosticRun,r['id']);row.execution_state='completed';row.history_state='failed'
        db.add(MemoryUseClaim(claim_id=str(uuid4()),consumer_kind='diagnostic',execution_id=r['id'],owner_id=str(uuid4()),
            target_epoch=1,request_hash=b'x'*32,state='unknown',created_deadline_at=row.deadline_at))
        await db.commit()
    assert (await client.get('/api/admin/memory-diagnostics/'+r['id'])).json()['data']['can_delete'] is False
    assert (await client.get('/api/admin/memory-diagnostics')).json()['data']['list'][0]['can_delete'] is False
    assert (await client.post('/api/admin/memory-diagnostics',json=request)).json()['data']['can_delete'] is False
    assert (await client.delete('/api/admin/memory-diagnostics/'+r['id'])).json()['code']==20126

@pytest.mark.asyncio
async def test_detail_does_not_bypass_candidate_pagination_with_selection_text(api,monkeypatch):
    client,service,jobs,actor=api
    r=(await client.post('/api/admin/memory-diagnostics',json=body())).json()['data']
    selected=[{'id':str(i),'rendered_text':'候选正文'+str(i)} for i in range(103)]
    monkeypatch.setattr(service,'execute',AsyncMock(return_value={'execution_state':'completed','frozen_versions':{},'context_sources':{},
        'candidate_snapshots':[],'selection_result':{'selected':selected,'initial_selected':selected,'removed':[],'route_counts':{'user':103}},'metrics':{}}))
    await service.run(r['id'])
    detail=(await client.get('/api/admin/memory-diagnostics/'+r['id'])).json()['data']
    assert 'selected' not in detail['selection_result'] and 'initial_selected' not in detail['selection_result']
    assert detail['selection_result']['selected_count']==103

def test_actual_main_registers_every_target_api_and_openapi_schema():
    from backend.main import app
    paths=app.openapi()['paths']
    expected={
        '/api/admin/memory-diagnostics':{'get','post'},
        '/api/admin/memory-diagnostics/{execution_id}':{'get','delete'},
        '/api/admin/memory-index-maintenance/tasks':{'get'},
        '/api/admin/memory-index-maintenance/tasks/{task_id}':{'get'},
        '/api/admin/memory-index-maintenance/tasks/{task_id}/retry':{'post'},
        '/api/admin/memory-index-maintenance/history/{record_id}':{'delete'},
        '/api/admin/memory-index-maintenance/backfills':{'get'},
        '/api/admin/memory-index-maintenance/backfills/{run_id}':{'get'},
        '/api/admin/memory-index-maintenance/backfills/{run_id}/items':{'get'},
    }
    for path,methods in expected.items():assert set(paths[path])==methods

@pytest.mark.asyncio
async def test_expired_request_and_unknown_user_never_schedule(api):
    client,service,jobs,actor=api
    old=get_or_create_publish_id(now=datetime.utcnow()-timedelta(seconds=121))
    assert (await client.post('/api/admin/memory-diagnostics',json={**body(),'request_id':old})).json()['code']==20123
    assert (await client.post('/api/admin/memory-diagnostics',json={**body(),'user_id':999999})).json()['code']==20125
    assert jobs==[]

@pytest.mark.asyncio
async def test_get_dependency_fault_is_unavailable_and_never_echoes_config_secret(api,monkeypatch,caplog):
    client,service,jobs,actor=api
    def broken():raise ConnectionError('step017-config-only-secret-marker')
    monkeypatch.setattr(service,'sessions',broken)
    r=(await client.get('/api/admin/memory-diagnostics')).json()
    assert r['code']==20129 and r['data'] is None
    assert 'step017-config-only-secret-marker' not in str(r)+caplog.text and not jobs

@pytest.mark.asyncio
async def test_finished_execution_can_use_persistence_margin_without_heartbeat_cancelling(api,monkeypatch):
    import asyncio
    client,service,jobs,actor=api
    r=(await client.post('/api/admin/memory-diagnostics',json=body())).json()['data']
    async def short_pulse(row,worker):
        await asyncio.sleep(.02);worker.cancel()
    async def execute(row):return {'execution_state':'completed','frozen_versions':{},'context_sources':{},'candidate_snapshots':[],'selection_result':{},'metrics':{}}
    save=service.save_snapshot
    async def delayed_save(row,result):
        await asyncio.sleep(.04);await save(row,result)
    monkeypatch.setattr(service,'_heartbeat',short_pulse);monkeypatch.setattr(service,'execute',execute);monkeypatch.setattr(service,'save_snapshot',delayed_save)
    await service.run(r['id'])
    assert (await service.detail(r['id'],actor))['history_state']=='saved'

@pytest.mark.asyncio
async def test_inactive_fence_is_controlled_and_precommit_delete_failure_is_unavailable(api,monkeypatch):
    client,service,_,actor=api
    r=(await client.post('/api/admin/memory-diagnostics',json=body())).json()['data']
    from backend.models.memory_control import MemoryRuntimeFence
    async with service.sessions() as db:
        fence=await db.get(MemoryRuntimeFence,service.environment_id);fence.mode='maintenance';await db.commit()
    assert (await client.post('/api/admin/memory-diagnostics',json=body())).json()['code']==20126
    assert (await client.delete('/api/admin/memory-diagnostics/'+r['id'])).json()['code']==20126
    monkeypatch.setattr(service,'_fence',AsyncMock(side_effect=ConnectionError('synthetic_private_error')))
    response=(await client.delete('/api/admin/memory-diagnostics/'+r['id'])).json()
    assert response['code']==20129 and 'synthetic_private_error' not in str(response)
