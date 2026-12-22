import asyncio
import json
import time
from dataclasses import replace
from unittest.mock import AsyncMock

import httpx
import pytest
from backend.services.chat_lifecycle import LostOwnership
from backend.services.memory_effective_config import Secret
from backend.services.memory_query_router import RouterProvider, parse_decision, route_query
from backend.services.memory_provider_service import ProviderError
from tests.test_chat_execution_context import synthetic_context, freeze
from tests.test_memory_prompt_selection import Counter, MODEL


@pytest.mark.parametrize("text", ['{}','[]','false','null','{"need_memory_query":0}','{"need_memory_query":"false"}',
    '{"need_memory_query":null}','{"need_memory_query":false,"extra":1}','{"need_memory_query":true,"need_memory_query":false}',
    '```json\n{"need_memory_query":false}\n```','{"need_memory_query":false} explanation'])
def test_invalid_boolean(text):
    with pytest.raises(ValueError): parse_decision(text)


async def make_context():
    raw = synthetic_context()
    config = replace(raw.config, router=raw.config.router.model_copy(update={"enabled":True}),
                     profiles={"counter":{**raw.config.profiles["counter"],"input_limit":224000}})
    return await freeze(replace(raw,config=config),Counter())


@pytest.mark.asyncio
@pytest.mark.parametrize("case,decision,reason,calls", [
    ("true",True,"model_decision",1),("false",False,"model_decision",1),("soft",None,"provider_error",1),
    ("late",None,"timeout",1),("malformed",None,"invalid_response",1),
    ("truncated",None,"current_input_truncated",0),("capacity",None,"router_input_over_budget",0),
    ("disabled",None,"disabled",0)])
async def test_single_call_and_path(case,decision,reason,calls):
    context = await make_context()
    clock = [100]
    if case=="disabled":
        context = replace(context,raw=replace(context.raw,config=replace(context.raw.config,
            router=context.raw.config.router.model_copy(update={"enabled":False}))))
    if case=="truncated": context = replace(context,current_input_start=1)
    if case=="capacity": context = replace(context,current_input="长"*55000)
    async def respond(prompt):
        assert context.history.rendered_text in prompt and "隐藏" not in prompt
        if case=="late": clock[0] += 7
        if case=="soft": raise ProviderError("error")
        if case=="malformed": return "{}"
        return json.dumps({"need_memory_query":case=="true"})
    provider = AsyncMock(side_effect=respond)
    result = await route_query(context,counter=Counter(),provider=provider,check_execution=AsyncMock(),
        original_deadline=280,rewrite_deadline=145,clock=lambda:clock[0])
    assert (result.decision,result.reason,result.calls)==(decision,reason,calls)
    assert result.path==("skip" if decision is False else "retrieval") and provider.await_count==calls


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [LostOwnership(),asyncio.CancelledError(),TimeoutError("deadline_exceeded")])
async def test_loss_after_false_propagates(error):
    with pytest.raises(type(error)):
        await route_query(await make_context(),counter=Counter(),provider=AsyncMock(return_value='{"need_memory_query":false}'),
            check_execution=AsyncMock(side_effect=[None,None,error]),original_deadline=time.monotonic()+180,
            rewrite_deadline=time.monotonic()+45)


@pytest.mark.asyncio
async def test_single_http_attempt_and_short_profile():
    requests=[]
    def server(request):
        requests.append(json.loads(request.content))
        return httpx.Response(503)
    async with httpx.AsyncClient(transport=httpx.MockTransport(server)) as client:
        provider=RouterProvider("https://fixture.invalid",MODEL,Secret("fixture"),client=client)
        with pytest.raises(ProviderError):
            await provider("test")
    assert len(requests)==1 and requests[0]["thinking"]=={"type":"disabled"} and requests[0]["max_tokens"]==64


@pytest.mark.asyncio
@pytest.mark.parametrize("profile,host,key,expected_model", [
    ("inherit_reply", "ark.example", "ark-test", MODEL),
    ("deepseek-flash", "deepseek.example", "flash-test", "deepseek-flash"),
])
@pytest.mark.parametrize("thinking", [False, True])
async def test_selected_router_sends_to_its_own_provider(monkeypatch, profile, host, key, expected_model, thinking):
    from backend.services.memory_config_schema import DEFAULT_ROUTER

    for name, value in {
        "VOLC_ENDPOINT": "https://ark.example/api/v3", "VOLC_ACCESS_KEY": "ark-test",
        "DEEPSEEK_BASE_URL": "https://deepseek.example/v1", "DEEPSEEK_API_KEY": "flash-test",
    }.items():
        monkeypatch.setenv(name, value)
    router = DEFAULT_ROUTER.model_copy(update={"model_profile_id": profile, "thinking_enabled": thinking})
    provider = RouterProvider.from_config(router, MODEL)
    def respond(request):
        assert request.url.host == host and request.url.path.endswith("/chat/completions")
        assert request.headers["authorization"] == "Bearer " + key
        body = json.loads(request.content)
        assert body["model"] == expected_model
        assert body["thinking"]["type"] == ("enabled" if thinking else "disabled")
        if thinking:
            assert body["reasoning_effort"] == "low" and body["max_tokens"] > 64
        return httpx.Response(200, json={"choices": [{"message": {
            "reasoning_content": "internal", "content": '{"need_memory_query":false}'}}]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider.client = client
        assert parse_decision(await provider("合成问题")) is False


@pytest.mark.asyncio
async def test_shared_rewrite_deadline_and_capacity_fallback():
    from backend.services.memory_retrieval_pipeline import run_pipeline
    from backend.services.memory_hybrid_retrieval import RouteResult
    from tests.test_memory_effective_config import ENV, record
    from backend.services.memory_effective_config import resolve_effective_memory_config, CONFIG_KEYS
    from backend.services.memory_effective_config import TARGET_COLLECTION
    env = {**ENV, "dashvector": {**ENV["dashvector"], "collection_name": TARGET_COLLECTION}}
    config = await resolve_effective_memory_config(None,env=env,reader=AsyncMock(return_value={k:record() for k in CONFIG_KEYS}))
    async def retrieve(route, query, budget):
        return RouteResult(route,query.question)
    now = [5]
    async def delayed(prompt):
        now[0] = 46
        return '{"UserProfileQueryQuestion":"无"}'
    async def run(**kwargs):
        return await run_pipeline(config=config,original_input="原输入",prompt="合成",original_deadline=180,
            retrieve=retrieve,rank=AsyncMock(return_value=()),clock=lambda:now[0],**kwargs)
    result = await run(rewrite=delayed,rewrite_deadline=45)
    assert result.rewrite_deadline == 45 and result.queries.routes["user"].question == "原输入"
    skip = AsyncMock()
    result = await run(rewrite=skip,rewrite_deadline=45,rewrite_allowed=False)
    skip.assert_not_awaited()
    assert set(result.routes) == {"cg","cp","ck","user"} and result.queries.routes["user"].question=="原输入"
    now[0] = 5
    legacy = await run(rewrite=AsyncMock(return_value="{}"))
    assert legacy.rewrite_deadline == 50
    with pytest.raises(LostOwnership):
        await run(rewrite=AsyncMock(),check_execution=AsyncMock(side_effect=LostOwnership()))


def test_frozen_history_and_missing_relationship_in_rewrite():
    from types import SimpleNamespace
    from backend.services.query_rewrite_service import _build_step1_5_prompt
    history = "\n".join(f"第{i}轮：历史合成" for i in range(1,31))
    prompt = _build_step1_5_prompt(persona_text="同轮人设",round_context={"level_name":"陌生"},recent_conversations=[],
                                   rewrite_input="那家店",shared_history=SimpleNamespace(rendered_text=history))
    assert history in prompt and "第20轮：历史合成" in prompt and "暂无，初次互动" not in prompt
    assert "当前关系等级：陌生" in prompt and "缺少也不通过记忆补齐" in prompt
