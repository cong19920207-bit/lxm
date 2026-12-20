"""C20 / N48。供应商和对象存储均为受控样本。"""
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import select
from backend.models import VoiceUsage, ChatVoiceMessage, VoiceDraft
from backend.models.chat_lifecycle import ChatLifecycleEffect
from backend.services import chat_voice_usage as meter
from backend.services.chat_voice_storage import VoiceStorage
from tests.chat_ops_support import seed, GID
from tests.chat_voice_admin_support import admin_app
from tests.test_chat_voice_storage import Bucket
from tests.test_chat_voice_admission import case
from tests.test_chat_voice_projection import build, cap, credentials, published, mysql

URL="/api/admin/chat-voice/usage"


@pytest.mark.asyncio
async def test_receipt_replay_unknown_and_tariff(monkeypatch):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    monkeypatch.setenv("CHAT_VOICE_PROVIDER_REGION","east")
    monkeypatch.setenv("CHAT_VOICE_PROVIDER_TIER","A")
    monkeypatch.delenv("CHAT_VOICE_PRICES",raising=False)
    when=datetime(2026,10,30,16)
    async with admin_app() as (client,maker):
        await seed(maker)
        async with maker.begin() as db:
            for call in ("1","2","3","1","3"):
                await meter.record(db,meter.entry("test","tts",GID,
                    dict(call_id=call,model="standard",billed_chars=30,started_at=when,outcome="success",valid=True)))
            await meter.record(db,meter.entry("test","tts",GID,dict(call_id="1",model="standard",billed_chars=4),
                                              testing=True,at=when))
            await meter.record(db,meter.entry("test","tts",GID,dict(call_id="4",model="expressive",
                outcome="timeout_unknown"),at=when))
            for row in await db.scalars(select(ChatVoiceMessage)):
                row.created_at = datetime(2026,3,1)
        async with maker() as db:
            rows=await meter.calls(db,"test",None,None)
            assert len(rows)==5
            r=dict(environment="test",kind="tts",model="standard",unit="char",resource="seed-icl-2.0",
                   region="east",tier="A",basis="合同样例",currency="CNY",start="2026-10-30",end="2026-10-31",
                   price="0.1",per=10)
            costs=meter.summarize(rows,[r])
            assert next(x for x in costs if not x["testing"] and x["model"]=="standard")["amount"]=="0.9"
            for rates in ([],[r,r],[dict(r,tier="B")],[dict(r,start="2026-10-31")],[dict(r,basis="")]):
                assert all(x["amount"] is None for x in meter.summarize(rows,rates))
        for role in ("super_admin","ops_admin","observer","ai_trainer","tech_ops"):
            client.headers["Authorization"]="Bearer "+role
            data=(await client.get(URL+"?start=2026-10-31&end=2026-10-31")).json()["data"]
            assert ("items" in data)==(role not in ("ai_trainer","tech_ops"))
            assert sorted((x["count"],x["quantity"] or -1,x["unknown"]) for x in data["groups"])==[
                (1,-1,1),(1,4,0),(3,90,0)]
            assert all(x["amount"] is None for x in data["groups"])
            assert data["stock"]["objects"]==2
            assert "专用原文" not in str(data) and ".mp3" not in str(data)
            assert not (await client.get(URL+"?end=2026-10-30")).json()["data"]["groups"]


@pytest.mark.asyncio
async def test_cancelled_and_object_request_metering(monkeypatch):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    async with admin_app() as (client,maker):
        from backend.services.chat_voice_drafts import Upload
        from backend.services.chat_voice_asr import Usage
        did=str(uuid4())
        now=datetime.utcnow()
        async with maker.begin() as db:
            db.add(VoiceDraft(draft_id=did,user_id=1,environment="test",terminal="wechat",asr_ref="demo",
                config_version=1,request_id=b"local",asr_revision=b"a"*32,state="cancelled",samples=0,
                created_at=now,expires_at=now,ticket_expires_at=now))
        store=VoiceStorage(Bucket(),"test")
        await Upload(maker,1,did,None,store).usage(Usage("asr",did,False,now,"interrupted",1270))
        ref=store.reserve("user",b"sample")
        await meter.storage_io(maker,store,"upload",ref,"user",b"sample",reserved=ref)
        assert await meter.storage_io(maker,store,"read",ref,ref,(1,3),playback=True)==b"amp"
        client.headers["Authorization"]="Bearer super_admin"
        data=(await client.get(URL)).json()["data"]
        assert sum(x["count"] for x in data["groups"] if x["kind"]=="request")==5
        assert [x["quantity"] for x in data["groups"] if x["kind"]=="playback"]==[3]
        asr=next(x for x in data["items"] if x["kind"]=="asr")
        assert asr["draft_state"]=="cancelled" and asr["quantity"]==1270 and asr["subject"]==did


@pytest.mark.asyncio
async def test_two_provider_calls_one_business_commit(case,cap,monkeypatch):
    admission,_=await build(case,cap,monkeypatch,input_kind="voice")
    async with case[0]() as db:
        rows=list(await db.scalars(select(VoiceUsage).where(VoiceUsage.kind=="tts")))
        assert len(rows)==2 and {x.subject for x in rows}=={admission.generation_id}
        assert sum(bool(x.valid) for x in rows)==1
        assert len(list(await db.scalars(select(ChatLifecycleEffect.id).where(
            ChatLifecycleEffect.owner_id==admission.generation_id,ChatLifecycleEffect.effect_kind=="step6"))))==1
