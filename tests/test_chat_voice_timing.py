"""PRD §10.7 的计时示例，和真实受理、换代及账号隔离。"""
from datetime import datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import select

from backend.models import ChatGroupAttempt, ChatVoiceMessage
from backend.models.chat_lifecycle import ChatGeneration
from backend.routers import chat_voice_media as media
from backend.services import chat_voice_timing as timing
from backend.utils.auth_middleware import get_current_user
from tests.test_chat_voice_admission import (case, send, success, running, recording, terminate,
                                             retry, eligibility, pytestmark as integration)
from tests.test_chat_voice_projection import build
from tests.test_chat_voice_synthesis import cap, published, credentials


def test_examples():
    action = dict(source="release", clock_id="here", first=5000, t0=5000,
                  server_at_origin=0, uncertainty_ms=10)
    result = dict(clock_id="here", t5=9100, t6=9200, voice=9200, t7=10500)
    measured = timing.durations(dict(action=action,result=result), accepted_at=datetime(1970,1,1,0,0,6,300000))
    assert [measured[k+"_ms"] for k in ("received","ready","complete","first_voice")] == [4100,4200,5500,4200]
    assert measured["render_ms"] == 100 and measured["remaining_ms"] == 1300
    assert measured["to_accepted_ms"] == measured["first_to_accepted_ms"] == 1300
    later = {**action, "source":"retry_send","first":0,"t0":120000,"failures":[5000]}
    end = dict(clock_id="here", t5=124000, t6=125000, t7=125000)
    values = timing.durations(dict(action=later,result=end))
    assert [values[k+"_ms"] for k in ("received","ready","original_ready")] == [4000,5000,125000]
    assert "first_voice_ms" not in values and "to_accepted_ms" not in values
    paused = {**later, "pauses":[[120100,123600]]}
    values = timing.durations(dict(action=paused,result=end))
    assert values["ready_ms"] == 5000 and values["paused_ms"] == 3500 and values["resume_ready_ms"] == 1400
    second = dict(action=dict(source="retry_reply",clock_id="here",t0=123000),result=end)
    values = timing.durations(second,dict(action=later))
    assert values["retry_received_ms"]==1000 and values["retry_ready_ms"]==2000 and values["ready_ms"]==5000
    assert "ready_ms" not in timing.durations(second,dict(action={**later,"clock_id":"other"}))
    assert "ready_ms" not in timing.durations(dict(action=later,result={**end,"page":"clock_error"}))
    failed = timing.durations(dict(action=action,result=dict(clock_id="here",failure=5300)))
    assert failed["failure_ms"]==300 and "received_ms" not in failed and "ready_ms" not in failed


def body(gid,key="A",**fields):
    return dict(kind="reply",operation="send",generation_id=gid,request_id=key,clock_id="local",
                page="foreground",action=dict(first=1000,t0=1500,source="retry_send",
                failures=[1250],pauses=[[1550,1590]]),**fields)


def test_order_and_redaction():
    accepted = body("g",outcome="success",round_id="r",t5=2000,t6=2100,t7=2200,voice=2150)
    timing.Observation.model_validate(accepted)
    for fields in ({"t5":1400},{"t6":1900},{"voice":2250},{"t7":2020},{"outcome":"unverified"},
                   {"failure":3000},{"text":"不能上报"},{"audio":"不能上报"},{"ticket":"不能上报"},
                   {"action":dict(first=1000,t0=1100,source="release")}):
        with pytest.raises(ValidationError):
            timing.Observation.model_validate({**accepted,**fields})


@pytest.mark.asyncio
async def test_no_reporting_dependency(caplog):
    failing = AsyncMock()
    failing.begin = lambda: (_ for _ in ()).throw(RuntimeError("private"))
    await timing.persist_server(failing, 1, "g", {"main_end": "end"})
    assert "chat_wait_server_unavailable" in caplog.text and "private" not in caplog.text


@pytest.mark.parametrize("entry", ["send","resend"])
@integration[0]
@integration[1]
async def test_real_binding(case, monkeypatch, entry):
    sessions = case[0]
    app = FastAPI()
    app.include_router(media.router)
    monkeypatch.setattr(media,"async_session_maker",sessions)
    owner = 1
    app.dependency_overrides[get_current_user] = lambda: owner
    b = await send(case,"B",content="先受理 B")
    a = await recording(case,"A")
    final = await send(case,"A",a.draft_id)
    gid = final.generation_id
    path = "/api/chat/voice/timing"
    async with AsyncClient(transport=ASGITransport(app=app),base_url="http://test") as client:
        async def post(event):
            return await client.post(path,json=event)
        assert "sampled_at" in (await post({"kind":"clock"})).json()["data"]
        assert (await post(body(gid,key="B",outcome="accepted"))).status_code==404
        accepted = body(gid,outcome="accepted")
        assert (await post({**accepted,"content":"private"})).status_code==422
        owner=2
        assert (await post(accepted)).status_code==404
        owner=1
        assert (await post(accepted)).status_code==200
        assert (await post(body(gid,outcome="unverified"))).status_code==200
        assert (await post(body(b.generation_id,key="B",outcome="superseded"))).status_code==200
        assert (await post(dict(kind="play",audio_id=a.audio_id,elapsed_ms=177))).status_code==200
        assert (await post(dict(kind="play",audio_id=a.audio_id,elapsed_ms=999))).status_code==200
        async with sessions() as db:
            attempt = await db.get(ChatGroupAttempt,gid)
            assert attempt.timing["plays"]=={str(attempt.trigger_message_id):177}
            assert (await db.get(ChatVoiceMessage,a.audio_id)).heard_at is None
            assert (await db.get(ChatGeneration,gid)).state=="pending"
        if entry=="resend":
            await terminate(case,final)
            assert (await post(body(gid,outcome="failed",failure=2000))).status_code==200
            final=await retry(case,"R",await eligibility(case))
            gid=final.generation_id
        await success(case,await running(case,final))
        async with sessions() as db:
            gen=await db.get(ChatGeneration,gid)
            assert gen.state=="success"
            rid=gen.round_id
        event = body(gid,outcome="success",round_id=rid,t5=4000,t6=4100,t7=4200)
        if entry=="resend":
            event.update(operation="resend",request_id="R",action=dict(source="retry_reply",first=3000,t0=3000))
        assert (await post({**event,"round_id":str(uuid4())})).status_code==404
        assert (await post({**event,"voice":4100})).status_code==404
        assert (await post(event)).status_code==200
        assert (await post({**event,"t6":4200,"t7":4500})).status_code==200
        await timing.persist_server(sessions,1,gid,{"dispatch":"first"})
        await timing.persist_server(sessions,1,gid,{"dispatch":"replay","context_end":"read"})
        async with sessions() as db:
            attempt=await db.get(ChatGroupAttempt,gid)
            origin=await timing.original_attempt(db,attempt)
            assert origin.timing["unknown"]["outcome"]=="unverified"
            assert attempt.timing["server"]=={"dispatch":"first","context_end":"read"}
            values=timing.durations(attempt.timing,origin.timing)
            assert values["ready_ms"]==2600 and values["original_ready_ms"]==3100
            assert (values.get("retry_ready_ms")==1100)==(entry=="resend")
            assert len(list(await db.scalars(select(ChatGeneration))))==(3 if entry=="resend" else 2)
            assert (await db.get(ChatGeneration,gid)).state=="success"


@integration[0]
@integration[1]
async def test_attempt_stages_and_missing_measurements(case, cap, monkeypatch):
    stages = {}
    token = timing.trace.set(stages)
    try:
        admission, sent = await build(case,cap,monkeypatch)
    finally:
        timing.trace.reset(token)
    assert {"tts_1_1_start","tts_1_1_end","save_1_ready","fallback_3"} <= set(stages)
    assert "save_3_ready" not in stages and "tts_2_1_start" not in stages
    sessions = case[0]
    gid = admission.generation_id
    await timing.persist_server(sessions,1,gid,stages)
    async with sessions.begin() as db:
        attempt = await db.get(ChatGroupAttempt,gid)
        gen = await db.get(ChatGeneration,gid)
        before = timing.snapshot(attempt,gen)
        assert before["missing"] == ["received_ms","ready_ms","complete_ms","first_voice_ms"]
        event = body(gid,key=sent["client_message_id"],outcome="success",round_id=gen.round_id,
                     t5=5500,t6=5600,t7=5750)
        assert not await timing.save_reply(db,1,timing.Observation(**event),None)
        assert await timing.save_reply(db,1,timing.Observation(**event,voice=5600),"iphone_safari")
        result = timing.snapshot(attempt,gen)
        assert result["missing"]==[] and result["durations"]["first_voice_ms"]==4100
        assert result["server"]["decision"] and result["server"]["accepted"]
        assert "processing_ms" not in result["durations"]
