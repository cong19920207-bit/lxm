"""Active-fence Step8 harness: real SQL, controlled providers/Redis, joined tasks."""
import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest_asyncio
from backend.models.memory_control import MemoryRuntimeFence
from backend.services import future_lifecycle as life
from backend.services import step8_subchain as step8
from backend.services import future_handler as handler
from backend.services.memory_business_guard import business_epoch
from backend.services.llm_service import parse_step5_output
from tests.test_future_lifecycle_mysql import seed

@pytest_asyncio.fixture
async def runtime(mysql_sessions,monkeypatch):
    slot=await seed(mysql_sessions)
    env='isolated:step015-'+uuid.uuid4().hex[:12];target=b'f'*32
    async with mysql_sessions() as db:
        db.add(MemoryRuntimeFence(environment_id=env,target_epoch=1,target_fingerprint=target,mode='active'));await db.commit()
    monkeypatch.setenv('MEMORY_RUNTIME_ENVIRONMENT_ID',env)
    token=business_epoch.set(dict(environment_id=env,target_epoch=1,target_fingerprint=target.hex()))
    for module in (life,step8,handler):monkeypatch.setattr(module,'async_session_maker',mysql_sessions)
    redis=AsyncMock();redis.get.return_value='persona';redis.exists.return_value=False
    redis.counted={};marks=set()
    async def count_once(script,n,mark,key,*args):
        if mark in marks:return 0
        marks.add(mark);redis.counted[key]=redis.counted.get(key,0)+1;return 1
    redis.eval.side_effect=count_once
    monkeypatch.setattr(step8,'get_redis',AsyncMock(return_value=redis))
    monkeypatch.setattr(handler,'get_redis',AsyncMock(return_value=redis))
    import backend.redis_client
    monkeypatch.setattr(backend.redis_client,'get_redis',AsyncMock(return_value=redis))
    monkeypatch.setattr(step8,'get_activity_description',AsyncMock(return_value='休息'))
    monkeypatch.setattr(step8,'_get_emotion_context',AsyncMock(return_value=None))
    monkeypatch.setattr(step8.agent_service,'calculate_action_score',AsyncMock(return_value=8))
    output=parse_step5_output('{"inner_monologue":"记得预约","messages":[{"type":"text","content":"预约时间到了"}],"emotion":{"label":"开心","confidence":0.8},"relation_change":{"delta":0},"future":{"time_natural":"无","action":"无"},"knowledge_expand":"否"}')
    build=AsyncMock(return_value=('prepared',));model=AsyncMock(return_value=output)
    monkeypatch.setattr(step8,'build_step8_prompt',build);monkeypatch.setattr(step8,'call_step8_model',model)
    safety=AsyncMock(return_value={'is_safe':True});step6=AsyncMock(return_value={"counts": {}, "items": []})
    monkeypatch.setattr(step8,'check_content',safety);monkeypatch.setattr(step8,'execute_step6',step6)
    monkeypatch.setattr(step8,'execute_step5_5',AsyncMock(return_value=None))
    try:yield SimpleNamespace(slot=slot,sessions=mysql_sessions,redis=redis,output=output,build=build,model=model,step6=step6,safety=safety)
    finally:
        await asyncio.wait_for(step8.drain_effects(),10)
        business_epoch.reset(token)
