import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from backend.database import get_db
from backend.models.admin_config import AdminConfig
from backend.routers.admin import prompt_mgmt as routes
from backend.services import admin_config_service as config_module, step5_reply_config as settings
from backend.services.prompt_builder import SYSTEM_PROMPT_TEXT
from backend.utils.admin_auth import get_current_admin
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from backend.database import Base


@pytest_asyncio.fixture
async def sessions(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'reply-config.db'}")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()

LITE = 'doubao-seed-2-1-lite-260915'
CHARACTER = 'doubao-seed-character-260628'


@pytest.mark.asyncio
async def test_draft_tests_publication_rollback_and_concurrent_edit(sessions, monkeypatch):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    app = FastAPI()
    app.include_router(routes.router)
    actor = SimpleNamespace(id=1, username='fixture', role='super_admin')
    app.dependency_overrides[get_current_admin] = lambda: actor

    async def database():
        async with sessions() as db:
            yield db
            await db.commit()

    app.dependency_overrides[get_db] = database
    cache = AsyncMock()
    cache.get.return_value = None
    monkeypatch.setattr(config_module, 'get_redis', AsyncMock(return_value=cache))
    monkeypatch.setattr(routes, 'get_redis', AsyncMock(return_value=cache))
    monkeypatch.setattr(routes, 'get_activity_description', AsyncMock(return_value='合成活动'))
    monkeypatch.setattr(routes.PromptBuilder, '_get_persona_from_cache', AsyncMock(return_value='合成角色'))
    monkeypatch.setattr(routes.admin_config_service, '_get_keywords', AsyncMock(return_value=[]))
    monkeypatch.setattr(config_module, 'log_operation', AsyncMock())
    base = '/prompt/step5'
    command = {'confirm_text': 'CONFIRM', 'test_passed': True}
    mode = 'valid'
    enter, release = asyncio.Event(), asyncio.Event()
    sent = []

    async def provider(req):
        body = json.loads(req.content)
        sent.append(body)
        if mode == 'wait':
            enter.set()
            await release.wait()
        if mode == 'unavailable':
            return httpx.Response(404, json={'error': {'code': 'ModelNotOpen'}})
        if mode == 'search_timeout':
            raise httpx.ReadTimeout('synthetic response timeout', request=req)
        from backend.services.chat_voice_prompt import EXAMPLE
        content = json.dumps(EXAMPLE,ensure_ascii=False) if mode != 'parse_error' else '错误正文'
        message = {'content': content, 'reasoning_content': 'never render this'}
        result = {'model': body['model'], 'choices': [{'message': message}]}
        if mode == 'searched':
            result['usage'] = {'tool_usage': {'web_search': 2}}
            message['annotations'] = [{'type':'url_citation','url_citation':{'title':'公开资料','url':'https://example.org/source'}}]
        elif mode == 'skipped':
            result['usage'] = {'tool_usage': {'web_search': 0}}
        return httpx.Response(200, json=result)

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        monkeypatch.setattr(routes.llm_client, '_get_client', AsyncMock(return_value=upstream))

        async def test(draft):
            return (await client.post('/prompt/test', json={'test_input': '合成', 'mock_memories':['合成记忆'],
                                                           'use_draft': draft})).json()['data']['test_result']

        async def last():
            data = await current()
            return dict(active_version=data["version"], revision=(data["draft"] or {}).get("revision"))

        async def save(**fields):
            fields.update(await last(), include_voice_rules=True)
            return (await client.put(base+'/draft', json=fields)).json()['data']

        async def publish():
            return (await client.post(base+'/publish', json=dict(command,revision=(await last())['revision']))).json()['code']

        async def current():
            return (await client.get(base)).json()['data']

        assert (await current())['version'] == 0
        async with sessions() as db:
            db.add(AdminConfig(config_key=settings.KEY, version=1, config_value=SYSTEM_PROMPT_TEXT, is_active=True))
            await db.commit()
        assert (await current())['model_id'] == LITE
        await save(model_id=CHARACTER)
        await save(content=SYSTEM_PROMPT_TEXT+'\n合成配置')
        assert (await current())['draft']['config_value']['model_id'] == CHARACTER
        assert await publish() != 0
        assert (await test(False))['success'] and await publish() != 0
        for mode in ['unavailable','parse_error']:
            result = await test(True)
            assert result['error'] and not result['success'] and await publish() != 0

        mode = 'wait'
        running = asyncio.create_task(test(True))
        await asyncio.wait_for(enter.wait(), 4)
        await save(thinking_enabled=True)
        release.set()
        result = await running
        assert result['success'] and not result['publish_ready'] and await publish() != 0
        mode = 'valid'
        assert (await test(True))['publish_ready']
        assert sent[-1]['model'] == CHARACTER and sent[-1]['thinking'] == {'type':'enabled'}
        assert await publish() == 0
        published = await current()
        assert (published['version'],published['model_id'],published['thinking_enabled']) == (2,CHARACTER,True)
        recreated = await save(content=published['content'])
        assert recreated['config_value']['model_id'] == CHARACTER and recreated['config_value']['thinking_enabled']
        await test(True)
        assert (await client.request('DELETE',base+'/draft',json=await last())).json()['code']==0
        assert not (await current())["has_draft"]
        await save(content=published['content'])
        assert await publish() != 0
        assert (await client.put(base+'/draft',json={'model_id':'invalid'})).status_code==422
        legacy = dict(await last(),version=1,confirm_text="CONFIRM")
        rejected = (await client.post(base+'/rollback',json=legacy)).json()
        assert rejected['code'] != 0 and "语音规则" in str(rejected)
        assert (await current())["version"] == 2
        assert (await client.post(base+'/restore', json=legacy)).json()["code"] == 0
        assert (await current())["draft"]["compatibility"]
        assert await publish() != 0
        assert not (await test(True))["publish_ready"]
        assert (await current())["version"] == 2
        await save(content=SYSTEM_PROMPT_TEXT)
        assert await publish() != 0
        assert (await test(True))["publish_ready"] and await publish() == 0
        restored = await current()
        assert (restored['version'],restored['model_id'],restored['thinking_enabled']) == (3,LITE,False)
        assert (await client.get(base+'/history/2')).json()['data']['content']['model_id'] == CHARACTER
        assert restored['reasoning_effort'] == 'default' and restored['web_search_enabled'] is False
        assert 'reasoning_effort' not in sent[-1] and 'web_search_options' not in sent[-1]
        # 兼容历史版本仍需原测试证据和当前依赖；回滚生成新版本。
        body = dict(await last(),version=2,confirm_text="CONFIRM")
        assert (await client.post(base+'/rollback',json=body)).json()['code']==0
        assert (await current())["model_id"] == CHARACTER and (await current())["version"] == 4
        assert (await client.post(base+'/rollback',json=body)).json()['code']!=0
        assert (await client.post(base+'/rollback',json=dict(await last(),version=3,confirm_text="CONFIRM"))).json()["code"]==0
        await save(model_id=settings.TURBO_MODEL, reasoning_effort='high', web_search_enabled=True)
        mode = 'search_timeout'
        before = len(sent)
        timed_out = await test(True)
        assert len(sent) == before + 1 and sent[-1]['reasoning_effort'] == 'high'
        assert not timed_out['success'] and not timed_out['publish_ready'] and await publish() != 0
        await save(reasoning_effort='medium')
        invalid = await client.put(base+'/draft',json={'thinking_enabled':False,'reasoning_effort':'high'})
        assert invalid.status_code == 422
        for mode, expected in [('valid',None), ('skipped',0)]:
            proof = await test(True)
            assert proof['success'] and proof['web_search_count'] == expected
            assert not proof['publish_ready'] and await publish() != 0
        mode = 'searched'
        proof = await test(True)
        assert proof['publish_ready'] and proof['web_search_count'] == 2
        assert proof['search_sources'] == [{'title':'公开资料', 'url':'https://example.org/source'}]
        assert sent[-1]['model'] == settings.TURBO_MODEL and sent[-1]['web_search_options'] == {}
        assert sent[-1]['reasoning_effort'] == 'medium' and sent[-1]['thinking'] == {'type':'enabled'}
        assert await publish() == 0
        turbo = await current()
        assert turbo['reasoning_effort'] == 'medium' and turbo['web_search_enabled'] is True
        await save(reasoning_effort='low')
        assert await publish() != 0
        await save(thinking_enabled=False, web_search_enabled=False)
        mode = 'valid'
        assert (await test(True))['publish_ready']
        assert sent[-1]['thinking'] == {'type':'disabled'}
        assert 'reasoning_effort' not in sent[-1] and 'web_search_options' not in sent[-1]
        passed = await last()
        assert (await client.put(base+'/draft', json=dict(passed,revision="stale",content=SYSTEM_PROMPT_TEXT))).json()["code"] != 0
        assert (await last()) == passed
        monkeypatch.setenv("CHAT_VOICE_ENV","another-environment")
        assert await publish() != 0
        monkeypatch.setenv("CHAT_VOICE_ENV","test")
        async with sessions.begin() as db:
            db.add(AdminConfig(config_key="step5_5_enabled",version=1,is_active=True,config_value="true"))
        assert await publish() != 0
        assert (await client.post(base+'/rollback',json=dict(passed,version=2,confirm_text="CONFIRM"))).json()["code"]!=0
        history = (await client.get(base+'/history')).json()["data"]["list"]
        assert all(h["rollback_error"] for h in history)
        assert (await test(True))["publish_ready"] and await publish() == 0
        actor.role = 'observer'
        assert (await client.get(base)).status_code==200
        for method,path,body in [('put',base+'/draft',{'thinking_enabled':True}),('post',base+'/publish',command),
                                  ('post','/prompt/test',{'test_input':'测试'}),('post',base+'/rollback',{'version':1,'confirm_text':'CONFIRM'})]:
            assert (await client.request(method,path,json=body)).status_code==403
