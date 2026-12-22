"""Isolated fixtures for OpenAPI chat tests."""

from backend.database import get_db
from backend.models.memory_control import MemoryRuntimeFence
from backend.models.user import User
from backend.services import chat_lifecycle as life
from backend.services.memory_business_guard import business_epoch
from backend.services.memory_config_schema import PROMPT_DEFAULTS
from backend.services.memory_config_schema import vector_effective
from backend.services.memory_effective_config import EffectiveMemoryConfig
from dataclasses import replace
from fastapi import FastAPI
from httpx import ASGITransport
from httpx import AsyncClient
from unittest.mock import AsyncMock
import asyncio
import pytest_asyncio
import uuid


async def seed(sessions):
    async with sessions() as db:
        user=User(username=uuid.uuid4().hex[:20],password_hash='test')
        db.add(user);await db.commit();return user.id


FP = 'aa' * 32


ENC = 'test-encoder'


def config():
    return EffectiveMemoryConfig('snapshot', vector_effective(None), {}, {}, {}, 'reply', FP,
                                 target_epoch=1, encoder_version=ENC)


MODEL = 'doubao-seed-2-1-lite-260915'


COUNTER_PROFILE = {'id':f'ark-tokenization:{MODEL}:render-v1', 'model':MODEL,
    'endpoint':'https://ark.cn-beijing.volces.com/api/v3/tokenization', 'envelope_reserve':64,
    'timeout_ms':5000, 'max_retry':1}


def cfg(**budgets):
    return replace(config(), prompt={**PROMPT_DEFAULTS, **budgets}, reply_model=MODEL,
                   profiles={'counter':COUNTER_PROFILE})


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
