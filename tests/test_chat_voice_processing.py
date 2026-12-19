import asyncio
from datetime import datetime, timedelta
import json
import os
from unittest.mock import AsyncMock

import httpx
import pytest
from backend.models import ChatGroupAttempt
from backend.services import chat_voice_processing as proc, step5_5_service as shared, chat_lifecycle as life
from backend.services.chat_voice_reply import inspect_reply
from backend.utils.llm_client import LLMClient
from tests.test_chat_voice_reply import verdict, response
from tests.test_chat_voice_admission import case
from tests.test_chat_voice_decision import submit, settle, at


pytestmark = pytest.mark.asyncio
NOW = datetime(2026,12,19)
DEADLINE = NOW + timedelta(seconds=180)


@pytest.fixture
def controls(monkeypatch):
    switch = AsyncMock(return_value=False)
    monkeypatch.setattr(shared.admin_config_service,"get_active_config",switch)
    monkeypatch.setattr("backend.utils.llm_client.get_volc_api_key",lambda:"fixture")
    monkeypatch.setattr("backend.utils.llm_client.get_volc_endpoint",lambda:"https://fixture.invalid")
    return switch


def output(kind,knowledge="是",confidence=.2):
    return inspect_reply(response(voice_request="auto",knowledge_expand=knowledge,reply_mode=(
        "text" if kind=="text" else "voice"),need_voice_processing=kind!="direct",
        emotion=dict(label="开心",confidence=confidence)))


@pytest.mark.parametrize("enabled,draws,knowledge,expected",[
    (False,[],"是",0),(True,[.12,.5],"是",0),(True,[.119,.6],"是",1),
    (True,[.99,.499],"是",1),(True,[.01,.01],"是",1),(True,[.25],"否",0),(True,[.01],"否",1)])
async def test_only_one_text_call_on_union(monkeypatch,controls,enabled,draws,knowledge,expected):
    controls.return_value = enabled
    values = iter(draws)
    monkeypatch.setattr(shared.random,"random",lambda:next(values))
    calls = []
    def transport(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200,json={"choices":[{"message":{"content":'[{"type":"voice","content":"不准"}]'}}]})
    item = output("text",knowledge)
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        client = LLMClient()
        client._client = http
        result = await proc.dispatch(item,verdict(item),DEADLINE,AsyncMock(return_value="合成文字任务"),
                                     client=client,clock=lambda:NOW)
    assert next(values,None) is None and controls.await_count==1
    assert result.calls==len(calls)==expected
    assert result.reason==("returned" if expected else "not_sampled" if enabled else "switch_off")
    if expected:
        assert calls[0]["messages"][0]["content"]=="合成文字任务"
        with pytest.raises(ValueError):
            shared.parse_step5_5_output(result.raw)


@pytest.mark.parametrize("kind",["text","voice"])
@pytest.mark.parametrize("fault,reason",[(502,"http_error"),("reset","connection_error"),("timeout","timeout")])
async def test_single_http_even_on_failure(monkeypatch,controls,kind,fault,reason):
    controls.return_value = True
    monkeypatch.setattr(shared.random,"random",lambda:0.)
    attempts = []
    def transport(request):
        attempts.append(request)
        if fault=="reset":
            raise httpx.ReadError("fixture")
        if fault=="timeout":
            raise httpx.ReadTimeout("fixture")
        return httpx.Response(fault)
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        client = LLMClient()
        client._client = http
        item = output(kind)
        result = await proc.dispatch(item,verdict(item),DEADLINE,AsyncMock(return_value=kind),
                                     client=client,clock=lambda:NOW)
        assert result.path==kind and result.reason==reason and not result.raw
        assert len(attempts)==result.calls==1
        assert controls.await_count==int(kind=="text")
        if fault==502 and kind=="text":
            # 其他调用方仍保留默认重试策略。
            monkeypatch.setattr("backend.utils.llm_client.LLM_RETRY_BASE_DELAY",0)
            with pytest.raises(httpx.HTTPStatusError):
                await client.chat_completion("其他业务")
            assert len(attempts)==4


@pytest.mark.parametrize("kind",["voice","direct"])
@pytest.mark.parametrize("knowledge,confidence",[("是",.01),("是",1.),("否",.99)])
async def test_voice_never_draws_or_reads_text_switch(controls,kind,knowledge,confidence):
    item = output(kind,knowledge,confidence)
    called = []
    def transport(request):
        called.append(request.extensions["timeout"]["read"])
        return httpx.Response(200,json={"choices":[{"message":{"content":"fixture"}}]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        client = LLMClient()
        client._client = http
        for budget,left in [(17,0),(18,1),(70,30)]:
            called.clear()
            build = AsyncMock(return_value="合成语音任务")
            result = await proc.dispatch(item,verdict(item),NOW+timedelta(seconds=budget),build,
                                         client=client,clock=lambda:NOW)
            assert called==([left] if kind=="voice" and left else [])
            assert build.await_count==result.calls==len(called)
            if not called:
                assert result.reason==("direct" if kind=="direct" else "insufficient_time")
    controls.assert_not_awaited()


@pytest.mark.skipif(os.getenv("CHAT_VOICE_MYSQL")!="1",reason="isolated MySQL opt in")
async def test_one_reservation_per_live_generation(case,controls,monkeypatch):
    admission = await submit(case,"我面试过了")
    handle,d = await settle(case,admission,at(10),action="keep",voice_request="auto",reply_mode="voice")
    item = output("voice")
    calls = []
    def transport(request):
        calls.append(request)
        return httpx.Response(502)
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        monkeypatch.setattr(proc.llm_client,"_client",http)
        results = await asyncio.gather(*(proc.run(case[0],handle,item,d.permission,AsyncMock(return_value="合成"))
            for _ in range(2)),return_exceptions=True)
        assert sum(isinstance(result,life.LostOwnership) for result in results)==1
        assert len(calls)==1
    async with case[0]() as db:
        attempt = await db.get(ChatGroupAttempt,handle.generation_id)
        assert attempt.delivery["processing"]=={"path":"voice","reason":"http_error","calls":1}
    controls.assert_not_awaited()
