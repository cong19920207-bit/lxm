"""AC33-a actual old POST; controlled reply only, mock strings never real retrieval."""
from types import SimpleNamespace
from unittest.mock import AsyncMock
from datetime import datetime
import json
import pytest,httpx
from fastapi import FastAPI
from backend.database import get_db
from backend.utils.admin_auth import get_current_admin
from tests.test_memory_diagnostics_admin import sessions

@pytest.mark.asyncio
async def test_old_prompt_api_current_draft_override_roles_and_zero_new_side_effects(sessions,monkeypatch,tmp_path):
    from backend.routers.admin import prompt_mgmt as route
    from backend.services.prompt_builder import PromptBuilder
    from backend.services import memory_retrieval_pipeline,query_rewrite_service,step6_orchestrator
    from backend.services.memory_business_writer import MemoryBusinessWriter
    from backend.services.memory_index_worker import MemoryIndexWorker
    from backend.services import chat_lifecycle,chat_queue_service
    from backend.utils.memory_vector_client import MemoryVectorClient
    from backend.config import get_volc_model
    app=FastAPI();app.include_router(route.router,prefix='/api/admin');actor=SimpleNamespace(id=1,username='fixture',role='super_admin')
    app.dependency_overrides[get_current_admin]=lambda:actor
    async def db_dep():
        async with sessions() as db:
            yield db
            await db.commit()
    app.dependency_overrides[get_db]=db_dep
    redis=AsyncMock();redis.get.return_value=None;monkeypatch.setattr(route,'get_redis',AsyncMock(return_value=redis))
    monkeypatch.setattr(route,'get_activity_description',AsyncMock(return_value='fixture activity'))
    monkeypatch.setattr(route.admin_config_service,'_get_keywords',AsyncMock(return_value=[]))
    monkeypatch.setattr(PromptBuilder,'_get_persona_from_cache',AsyncMock(return_value='fixture persona'))
    captured=[]
    async def reply(prompt, *, model, thinking, reasoning_effort, web_search_enabled):
        assert reasoning_effort == 'default' and web_search_enabled is False
        assert isinstance(prompt, str) and model == get_volc_model() and thinking is False
        captured.append(prompt)
        content = json.dumps({'messages': [{'type': 'text', 'content': '测试回复'}]})
        return {'model': model, 'choices': [{'message': {'content': content}}]}
    monkeypatch.setattr(route.llm_client, 'chat_completion', reply)
    prohibited=[]
    async def forbidden(*a,**kw):prohibited.append(True);raise AssertionError('old mock API invoked new side effect')
    monkeypatch.setattr(memory_retrieval_pipeline,'execute_memory_retrieval',forbidden)
    monkeypatch.setattr(query_rewrite_service,'execute_query_rewrite',forbidden)
    monkeypatch.setattr(MemoryBusinessWriter,'upsert',forbidden)
    monkeypatch.setattr(step6_orchestrator,'execute_step6',forbidden)
    monkeypatch.setattr(MemoryIndexWorker,'process',forbidden)
    monkeypatch.setattr(MemoryVectorClient,'full_upsert',forbidden)
    monkeypatch.setattr(chat_lifecycle,'admit',forbidden)
    monkeypatch.setattr(chat_queue_service,'schedule_debounced',forbidden)
    evidence=[]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://fixture') as client:
        saved = await client.put('/api/admin/prompt/step5/draft', json={'content':'合法草稿系统覆盖','active_version':0})
        assert saved.json()['code'] == 0
        for role in ('super_admin','ai_trainer','ops_admin','tech_ops','observer'):
            actor.role=role
            for draft in (False,True):
                res=await client.post('/api/admin/prompt/test',json={'test_input':'记得茶吗','mock_memories':['饮料：喜欢红茶'],'use_draft':draft})
                if role in ('super_admin','ai_trainer'):
                    payload=res.json();assert payload['code']==0,payload
                    out=payload['data'];assert out['full_prompt']==captured[-1] and out['token_estimate']==round(len(captured[-1])*1.5)
                    assert out['ai_reply']=='测试回复' and set(out)=={'full_prompt','ai_reply','persona_match','content_safety','token_estimate','test_result'}
                    assert out['test_result']['success'] and not out['test_result']['publish_ready']  # 六字段共享模板未绑定普通聊天协议
                    assert '饮料：喜欢红茶' in out['full_prompt']
                    if draft:assert '合法草稿系统覆盖' in out['full_prompt']
                    evidence.append({'role':role,'draft':draft,'length':len(out['full_prompt']),'token_estimate':out['token_estimate'],'keys':sorted(out)})
                else:assert res.status_code==403
    # Independently exercise the original legal builder override; HTTP retains
    # its original use_draft field, rather than inventing a public override field.
    async with sessions() as db:
        builder=PromptBuilder(db)
        relation=SimpleNamespace(level=1,growth_value=0,last_interaction_at=datetime.utcnow(),consecutive_login_days=1,relation_description=None,user_description=None,user_hobby_name=None,user_real_name=None,character_purpose=None,character_attitude=None)
        override=await builder.build_legacy_mock_prompt(user_id=1,user_input='覆盖验证',memories=[{'content':'旧mock正文','score':.9}],recent_conversations=[],relationship_info=relation,emotion_context={'label':'平静','confidence':.85},round_context={'time_description':'fixture time','activity_description':'fixture activity'},retrieval_results={},system_prompt_override='独立合法系统覆盖')
        assert isinstance(override,str) and '独立合法系统覆盖' in override and '旧mock正文' in override
    assert len(captured)==4 and prohibited==[]
    (tmp_path / 'prompt-api.json').write_text(json.dumps({'cases':evidence,'reply_calls':len(captured),'new_side_effects':0,'independent_override_length':len(override),'override_source':'original use_draft -> controlled system_prompt_override; no new request field'},ensure_ascii=False,indent=2))
