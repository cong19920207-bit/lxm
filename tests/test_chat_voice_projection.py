"""H5 端真实请求恢复和嵌套字段白名单。"""
from dataclasses import replace
from datetime import datetime
import json
from unittest.mock import AsyncMock,Mock
from uuid import uuid4

from sqlalchemy import select,func
import pytest

from backend.models import ChatGroupAttempt,ChatVoiceMessage as Media
from backend.models.chat_lifecycle import ChatLifecycleEffect
from backend.services import chat_lifecycle as life,chat_voice_synthesis as synth
from backend.services.chat_voice_processing import record
from backend.services.chat_voice_arrangement import Item,Arrangement,prepare_delivery
from backend.services.chat_voice_delivery import Delivery,prepare
from backend.services.chat_voice_decision import authorize
from backend.services.chat_voice_reply import inspect_reply
from tests.test_chat_voice_admission import case,path,recording
from tests.test_chat_voice_decision import mysql,submit,prepare as start
from tests.test_chat_voice_synthesis import cap,published,credentials,Provider
from tests.test_chat_voice_delivery import commit,SAFE
from tests.test_chat_voice_reply import response

pytestmark=[pytest.mark.asyncio,mysql]
PRIVATE = "测试内容不应自动展示"
INPUT = "用户的专用测试识别结果"
FALLBACK = "这一条改为文字"
NORMAL = "正常提醒"


async def build(case,cap,monkeypatch,*,input_kind="mixed",output_kind="mixed",visitor_reference=None):
    uid=str(uuid4())
    from backend.services.chat_voice_origin import H5Submission
    from backend.services import chat_service
    if input_kind=="mixed":
        await submit(case,"先发的文字")
    data=dict(content="我在这里") if input_kind=="text" else dict(voice_draft_id=(await recording(case,uid,INPUT)).draft_id)
    async with case[0]() as db:
        ad=await chat_service.submit(1,db,"send",uid,None,submission_origin=H5Submission(1,uid),
                                     visitor_reference=visitor_reference,**data)
    h,ctx=await start(case,ad)
    ctx=replace(ctx,turn=replace(ctx.turn,capability=cap))
    monkeypatch.setattr(synth,"current_capability",AsyncMock(return_value=cap))
    items={"text":(Item("text",NORMAL),),"voice":(Item("voice",PRIVATE,"natural"),),
           "mixed":(Item("voice",PRIVATE,"natural"),Item("text",NORMAL),Item("voice",FALLBACK,"natural"))}[output_kind]
    checked=inspect_reply(response(*(m.content for m in items),voice_request="auto",
        reply_mode="text" if output_kind=="text" else "voice"))
    d=await authorize(case[0],h,ctx,checked,safe=True)
    arr=Arrangement("processed","accepted",items)
    await record(case[0],h,d.permission,dict(path="text" if output_kind=="text" else "voice",reason="returned",calls=1))
    await record(case[0],h,d.permission,arr.record(),stage="arrangement")
    a=synth.Attempt(case[0],h,ctx,d,arr)
    async def provide(c,t,s,timeout):
        return await Provider("timeout_unknown" if t==FALLBACK else 6123).synthesize(c,t,s,timeout)
    clips=await synth.synthesize(a,client=Mock(synthesize=provide),storage=case[1]) if output_kind!="text" else ()
    assert await commit(Delivery(a,checked,clips,True))=="success"
    return ad,{"client_message_id":uid,**data}


def public(response):
    assert "no-store" in response.headers["cache-control"]
    for s in (PRIVATE,INPUT,".mp3","object_key","target_map","voice_id","transcript\"","sha256","signature"):
        assert s not in response.text
    if "text/event-stream" in response.headers["content-type"]:
        return [json.loads(s[6:]) for s in response.text.splitlines() if s.startswith("data: ")]
    return response.json()["data"]


@pytest.mark.parametrize("input_kind",["text","voice","mixed"])
async def test_replay_sse_history_forward_and_backward(case,cap,monkeypatch,input_kind):
    client=case[2]
    for output in ("mixed","text","voice"):
        ad,body=await build(case,cap,monkeypatch,input_kind=input_kind,output_kind=output)
        status=public(await client.get(path(ad.request_id)))
        assert status["processing_state"]=="success" and not status["can_resend"]
        messages=status["result"]["messages"]
        if input_kind!="text":
            voice=status["source_messages"][0]["voice"]
            assert voice["audio_id"] and voice["is_listened"] is None
        events=public(await client.post("/api/chat/send",json=body))
        assert events[0]["message_count"]==len(messages) and messages==events[-1]["messages"]
        if output=="text":
            assert any(e["type"]=="delta" for e in events)
        else:
            assert [e["type"] for e in events]==["meta","done"]
            first=messages[0]
            assert "content" not in first and first["type"]=="voice"
            assert first["voice"]==dict(audio_id=first["voice"]["audio_id"],duration_ms=6123,
                playable=True,transcript_available=True,is_listened=False)
            if output=="mixed":
                assert messages[-1]["content"]==FALLBACK and messages[-1]["voice_fallback"]
                assert "voice_fallback" not in messages[1]
        for displayed in range(len(messages)+1):
            seen={("assistant",i["id"]):i for i in messages[:displayed]}
            replay=public(await client.get(path(ad.request_id)))
            assert replay["status_observed_at"]>=status["status_observed_at"]
            assert replay=={**status,"status_observed_at":replay["status_observed_at"]}
            seen.update({("assistant",i["id"]):i for i in replay["result"]["messages"]})
            assert list(seen.values())==messages
    history=public(await client.get("/api/chat/history?page_size=50"))
    timeline=public(await client.get("/api/chat/timeline?limit=50"))
    newest=public(await client.get("/api/chat/timeline?limit=2"))
    previous=public(await client.get("/api/chat/timeline",params={"limit":50,"cursor":newest["next_cursor"]}))
    assert previous["items"]+newest["items"]==timeline["items"]
    for n in range(1,4):
        page=public(await client.get("/api/chat/timeline",params={"limit":50,"after":timeline["items"][n]["sort_seq"]}))
        assert page["items"]==timeline["items"][n+1:]
    assert {item["id"] for item in history["messages"]}=={it["id"] for it in timeline["items"]}
    for item in history["messages"]:
        same=next(t for t in timeline["items"] if t["id"]==item["id"] and t["source"]==item["role"])
        assert item["message_type"]==same["message_type"] and item["voice"]==same["voice"]
        if item["message_type"]=="voice":
            assert "content" not in item and "content" not in same
    async with case[0]() as db:
        assert await db.scalar(select(func.count()).select_from(ChatLifecycleEffect))==6


async def test_notice_is_independent_and_bound_to_last_id(case,monkeypatch):
    from backend.services import step5_5_service
    monkeypatch.setattr(step5_5_service.admin_config_service,"get_active_config",AsyncMock(return_value=False))
    client=case[2]
    for n,action in enumerate(("keep","disable","restore")):
        body=("这条请打字","接下来别发语音","可以听了")[n]
        ad=await submit(case,body)
        h,ctx=await start(case,ad)
        fields=dict(listening_state_action=action)
        if n:
            fields.update(trigger_message_id=ctx.turn.inputs[0].id,trigger_span=[0,len(body)+(50 if n==2 else 0)])
        if n==1:
            fields["time_kind"]="default"
        checked=inspect_reply(response("我在呢",voice_request="text_only",reply_mode="text",**fields))
        d=await authorize(case[0],h,ctx,checked,safe=True)
        arr=await prepare_delivery(case[0],h,ctx,checked,d,{},SAFE)
        assert await commit(await prepare(case[0],h,ctx,checked,d,arr,SAFE))=="success"
        events=public(await client.post("/api/chat/send",json={"content":body,"client_message_id":ad.request_id}))
        result=public(await client.get(path(ad.request_id)))["result"]
        assert sum("listening_notice" in ev for ev in events)==int(n==2)
        assert len(result["messages"])==events[0]["message_count"]==1
        assert ("listening_notice" in result)==(n==2)
        assert "listening_notice" not in result["messages"][0]
    expected=[dict(round_id=result["round_id"],message_id=result["messages"][-1]["id"],listening_notice="unconfirmed")]
    for endpoint in ("/api/chat/history","/api/chat/timeline"):
        assert public(await client.get(endpoint))["listening_notices"]==expected
