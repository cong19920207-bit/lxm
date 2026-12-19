"""同一轮分别经 H5 和 v1 读取。真实临时库，禁止供应商调用。"""
from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

from sqlalchemy import func,select
import pytest

from backend.models import ChatGroupAttempt, ConversationLog
from backend.models.chat_lifecycle import ChatGeneration,ChatResendQuota
from backend.routers.open.chat import router
from backend.schemas.open_chat import ChatRound, SubmissionStatus
from backend.services import chat_lifecycle as life,chat_service,chat_voice_synthesis as synth
from backend.services.chat_completed_history import read_completed_history
from backend.services.chat_voice_decision import authorize
from backend.services.chat_voice_arrangement import prepare_delivery
from backend.services.chat_voice_delivery import prepare
from backend.services.chat_voice_reply import inspect_reply
from backend.utils.open_api_auth import get_current_user_by_api_key
from tests.test_chat_voice_admission import case,eligibility,retry,terminate,send
from tests.test_chat_voice_decision import mysql,submit,prepare as start
from tests.test_chat_voice_delivery import commit,SAFE
from tests.test_chat_voice_projection import PRIVATE,INPUT,FALLBACK,NORMAL,build
from tests.test_chat_voice_synthesis import cap,published,credentials
from tests.test_chat_voice_reply import response

pytestmark=[pytest.mark.asyncio,mysql]
BASE="/api/open/v1/chat/"
TIMELINE={"id","source","sort_seq","content","created_at","emotion_label","is_read","trigger_type",
          "delivery_status","skipped_in_prompt"}


def connect(case):
    client = case[2]
    app = client._transport.app
    app.include_router(router)
    app.dependency_overrides[get_current_user_by_api_key]=lambda:1
    return client


def safe_http(result):
    assert result.status_code==200 and "no-store" in result.headers.get("cache-control","")
    for name in (PRIVATE,INPUT,"audio_id","object_key",".mp3","sha256","message_type","is_listened",
                 "transcript","call_id","voice_fallback","listening_notice","signature"):
        assert name not in result.text
    return result.json()


async def test_mixed_h5_round_same_v1_identity_and_replay(case,cap,monkeypatch):
    client=connect(case)
    ad,body=await build(case,cap,monkeypatch,input_kind="text")
    headers={"Idempotency-Key":ad.request_id}
    status_path=BASE+"submissions/send/"+life.encode_request_id(ad.request_id)
    status=safe_http(await client.get(status_path))["data"]
    assert SubmissionStatus.model_validate(status).model_dump()==status
    saved=status["result"]
    assert [m["content"] for m in saved["messages"]]==["[语音] 7秒",NORMAL,FALLBACK]
    assert ChatRound.model_validate(saved).model_dump()==saved
    for _ in range(2):
        answer=safe_http(await client.post(BASE+"send",headers=headers,json={"content":body["content"]}))
        assert answer["data"]==saved
    timeline=safe_http(await client.get(BASE+"timeline",params={"limit":2}))["data"]
    prev=safe_http(await client.get(BASE+"timeline",params={"cursor":timeline["next_cursor"]}))["data"]
    all_items=prev["items"]+timeline["items"]
    assert all(set(item)==TIMELINE for item in all_items)
    assert [item["id"] for item in all_items[1:]]==[m["id"] for m in saved["messages"]]
    assert all_items[1]["content"]=="[语音] 7秒"
    monkeypatch.setattr("backend.database.async_session_maker",case[0])
    monkeypatch.setattr(chat_service,"await_bundle_payload",AsyncMock(return_value={"error":True,"code":10110}))
    unknown=safe_http(await client.post(BASE+"send",headers=headers,json={"content":body["content"]}))
    assert unknown["code"]==10110 and unknown["data"]["result"]==saved
    async with case[0]() as db:
        turn=(await read_completed_history(db,1)).rounds[0]
        assert turn.messages[1].content==PRIVATE and "[语音]" not in turn.messages[1].render()
        assert await db.scalar(select(func.count()).select_from(ChatGeneration))==1


async def test_v1_original_recording_and_resend_replay(case,cap,monkeypatch):
    client=connect(case)
    ad=await submit(case,INPUT,voice=True)
    await terminate(case,ad)
    repeated=await retry(case,"original-retry",await eligibility(case))
    h,ctx=await start(case,repeated)
    ctx=replace(ctx,turn=replace(ctx.turn,capability=cap))
    checked=inspect_reply(response(PRIVATE,voice_request="auto",need_voice_processing=False))
    d=await authorize(case[0],h,ctx,checked,safe=True)
    arr=await prepare_delivery(case[0],h,ctx,checked,d,{},SAFE)
    from tests.test_chat_voice_synthesis import Provider
    monkeypatch.setattr(synth,"ChatTTS",lambda:Provider(750))
    monkeypatch.setattr(synth,"current_capability",AsyncMock(return_value=cap))
    assert await commit(await prepare(case[0],h,ctx,checked,d,arr,SAFE))=="success"
    await submit(case,"另一轮内容")
    replay=safe_http(await client.post(BASE+"resend",headers={"Idempotency-Key":"original-retry"}))
    assert replay["data"]["messages"][0]["content"]=="[语音] 1秒"
    status=safe_http(await client.get(BASE+"submissions/send/"+life.encode_request_id(ad.request_id)))["data"]
    assert status["result"]==replay["data"]
    items=safe_http(await client.get(BASE+"timeline"))["data"]["items"]
    assert items[0]["content"]=="[语音] 2秒" and items[0]["source"]=="user"
    assert all(set(item)==TIMELINE for item in items)


@pytest.mark.parametrize("conflict",[False,True])
async def test_open_new_only_voice_d3_or_conflict(case,monkeypatch,conflict):
    client=connect(case)
    body="只发语音且给我可点击链接" if conflict else "只发语音说声晚安"
    key=str(uuid4())
    async with case[0]() as db:
        ad=await chat_service.submit(1,db,"send",key,None,channel="open",content=body)
    h,ctx=await start(case,ad)
    checked=inspect_reply(response("晚安",voice_request="voice_only",reply_mode="text"))
    d=await authorize(case[0],h,ctx,checked,safe=True)
    banned=AsyncMock(side_effect=AssertionError("unexpected TTS"))
    monkeypatch.setattr(synth,"synthesize",banned)
    if conflict:
        assert d.permission.route=="status" and d.permission.reason=="conflict"
        assert await life.fail(h,"llm_failed",detail="conflict")
    else:
        assert d.permission.route=="d3" and d.permission.reason=="unsupported_channel"
        arr=await prepare_delivery(case[0],h,ctx,checked,d,{},SAFE)
        assert await commit(await prepare(case[0],h,ctx,checked,d,arr,SAFE))=="success"
    for _ in range(2):
        res=safe_http(await client.post(BASE+"send",json={"content":body},headers={"Idempotency-Key":key}))
        assert res["code"]==(10102 if conflict else 0)
        if not conflict:
            assert res["data"]["messages"][0]["content"]=="晚安"
    async with case[0]() as db:
        data=(await db.get(ChatGroupAttempt,h.generation_id)).delivery
        assert await db.scalar(select(func.count()).select_from(ChatGeneration))==1
        assert await db.scalar(select(func.count()).select_from(ConversationLog))==1+int(not conflict)
        if not conflict:
            assert data["final"]["items"][0]["fallback"]=="unsupported_channel"
            assert data["final"]["voice_satisfied"] is False
    banned.assert_not_called()


async def test_late_v1_cannot_pick_another_group(case):
    client=connect(case)
    for n in range(2):
        ad=await send(case,f"failed-{n}",content=f"不同文本{n}")
        await terminate(case,ad)
    assert safe_http(await client.post(BASE+"resend",headers={"Idempotency-Key":"late"}))["code"]==10107
    async with case[0]() as db:
        assert await db.scalar(select(func.count()).select_from(ChatGeneration))==2
        assert await db.scalar(select(func.count()).select_from(ChatResendQuota))==0


async def test_expired_binding_cannot_start_resend(case):
    client=connect(case)
    ad=await send(case,"old",content="过去的提问")
    await terminate(case,ad)
    async with case[0].begin() as db:
        gen=await db.get(ChatGeneration,ad.generation_id)
        gen.accepted_at=await life.db_now(db)-timedelta(seconds=life.TIMING.retention_seconds)
    assert safe_http(await client.post(BASE+"resend",headers={"Idempotency-Key":"stale"}))["code"]==10107
    async with case[0]() as db:
        assert await db.scalar(select(func.count()).select_from(ChatGeneration))==1
        assert await db.scalar(select(func.count()).select_from(ChatResendQuota))==0
