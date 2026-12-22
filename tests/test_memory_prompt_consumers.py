"""M4 consumer checks: preview GETs and the controlled legacy mock caller."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
import httpx
import pytest

from backend.database import get_db
from backend.utils.admin_auth import get_current_admin


@pytest.mark.asyncio
async def test_preview_http_outputs_make_zero_model_or_source_calls(monkeypatch):
    from backend.routers.admin.chat_prompt_view import router
    from backend.services import memory_retrieval_pipeline, memory_prompt_builder, memory_provider_service
    from backend.services.query_rewrite_service import _build_step1_5_prompt
    from backend.services.memory_token_budget import OfficialTextCounter
    app=FastAPI(); app.include_router(router,prefix='/api/admin')
    app.dependency_overrides[get_current_admin]=lambda: SimpleNamespace(id=1,role='observer')
    def forbidden(*args,**kwargs): pytest.fail('readonly preview invoked a model/source operation')
    monkeypatch.setattr(memory_retrieval_pipeline,'execute_memory_retrieval',forbidden)
    monkeypatch.setattr(memory_prompt_builder,'reserve_prompt',forbidden)
    monkeypatch.setattr(memory_provider_service,'embedding',forbidden)
    monkeypatch.setattr(memory_provider_service,'rerank',forbidden)
    monkeypatch.setattr(OfficialTextCounter,'count_many',forbidden)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://fixture') as client:
        outputs={}
        for step in ('step15','step3','step8'):
            r=await client.get('/api/admin/chat-prompt-view/'+step)
            assert r.status_code==200 and r.json()['code']==0
            outputs[step]=r.json()['data']
    assert outputs['step3']['selection_rules']==outputs['step8']['selection_rules']
    assert outputs['step3']['budget_source']==outputs['step8']['budget_source']=='code_defaults'
    assert len(outputs['step15']['variants'])==2


@pytest.mark.asyncio
@pytest.mark.parametrize('use_draft',[False,True],ids=['current','draft'])
async def test_legacy_prompt_http_mock_is_string_and_keeps_only_original_model_call(monkeypatch,use_draft):
    from backend.routers.admin import prompt_mgmt as router_module
    from backend.services.prompt_builder import PromptBuilder, MODULE_TOKEN_LIMITS, MAX_TOTAL_TOKENS
    from backend.services import memory_retrieval_pipeline, memory_prompt_builder
    app=FastAPI(); app.include_router(router_module.router,prefix='/api/admin')
    app.dependency_overrides[get_current_admin]=lambda: SimpleNamespace(id=1,role='ai_trainer')
    app.dependency_overrides[get_db] = lambda: AsyncMock()
    settings = router_module.replies
    current = settings.resolve({'content': 'current-source'})
    draft = settings.resolve({'content': 'draft-source'})
    monkeypatch.setattr(settings, 'active', AsyncMock(return_value=current))
    monkeypatch.setattr(settings, 'start_test', AsyncMock(return_value=(draft, 'revision', 'run')))
    monkeypatch.setattr(settings, 'finish_test', AsyncMock(return_value=True))
    monkeypatch.setattr(PromptBuilder,'_get_persona_from_cache',AsyncMock(return_value='fixture persona'))
    monkeypatch.setattr(PromptBuilder,'_load_token_limits',AsyncMock(return_value=(MAX_TOTAL_TOKENS,dict(MODULE_TOKEN_LIMITS))))
    monkeypatch.setattr(router_module,'get_activity_description',AsyncMock(return_value=''))
    monkeypatch.setattr(router_module,'get_redis',AsyncMock(return_value=object()))
    monkeypatch.setattr(router_module.admin_config_service,'_get_keywords',AsyncMock(return_value=[]))
    calls=[]
    async def original_model(prompt, *, model, thinking, reasoning_effort, web_search_enabled):
        assert reasoning_effort=="default" and web_search_enabled is False
        assert isinstance(prompt, str) and model == current.model_id and thinking is False
        calls.append(prompt)
        content = json.dumps({'messages': [{'type': 'text', 'content': 'fixture reply'}]})
        return {'model': model, 'choices': [{'message': {'content': content}}]}
    monkeypatch.setattr(router_module.llm_client, 'chat_completion', original_model)
    def forbidden(*args,**kwargs): pytest.fail('legacy mock escaped into the real memory chain')
    monkeypatch.setattr(memory_retrieval_pipeline,'execute_memory_retrieval',forbidden)
    monkeypatch.setattr(memory_prompt_builder,'reserve_prompt',forbidden)
    monkeypatch.setattr(PromptBuilder,'build_memory_prompt',forbidden)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://fixture') as client:
        r=await client.post('/api/admin/prompt/test',json={'test_input':'合成输入',
            'mock_memories':['合成旧mock正文'],'use_draft':use_draft})
    assert r.status_code==200 and r.json()['code']==0
    data=r.json()['data']
    assert calls==[data['full_prompt']]
    assert ('draft-source' if use_draft else 'current-source') in data['full_prompt']
    assert '合成旧mock正文' in data['full_prompt']
    assert data['token_estimate']==round(len(data['full_prompt'])*1.5)
