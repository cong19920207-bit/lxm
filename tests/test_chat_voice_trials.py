import asyncio
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import func, select

from backend.models import ConversationLog, ChatVoiceMessage, VoiceUsage
from backend.constants.realtime_voice_config import VOICE_CALL_CONFIG_KEY
from backend.services import chat_voice_samples as samples, chat_voice_trials as trials
from backend.services.chat_voice_asr import Cue, Usage, Recognition, End
from tests.chat_voice_admin_support import svc, AdminOperationLog
from tests.chat_voice_trial_fakes import trial_fakes
from tests.test_chat_voice_admin import ROLES, studio, credentials, post, settings

URL="/api/admin/chat-voice/service"
REQUEST={"id":"0"*32,"version":0,"revision":0,"confirm_cost":True}
COMPARE={**REQUEST,"sample":"chat","style":"all"}
ADMIN=SimpleNamespace(id=1)


def ratings(keys):
    return {l:dict(same="yes",tone=t if t!="call" else "natural",quality="good",preference="neutral")
            for l,t in keys.items()}


@pytest.mark.asyncio
@pytest.mark.parametrize("role",ROLES)
async def test_fees_and_roles(studio,role):
    client,maker=studio
    client.headers["Authorization"]="Bearer "+role
    with trial_fakes() as (calls,cache):
        info=await client.get(URL)
        assert info.status_code==200 and "test-secret" not in info.text and "S_synthetic" not in info.text
        assert not info.json()["data"]["baseline"]
        if role in ("tech_ops","super_admin"):
            for changes in ({"confirm_cost":False},{"style":"custom"},{"text":"user"},{"voice_id":"S_new"},
                            {"sample":"http://example.invalid"},{"revision":3},{"verified":True}):
                resp=await client.post(URL+"/compare",json=COMPARE|changes)
                assert resp.json()["code"]
            for changes in ({"recording":"id"},{"confirm_cost":1},{"audio":"url"}):
                assert (await client.post(URL+"/recognize",json=REQUEST|changes)).json()["code"]
        else:
            assert not info.json()["data"]["texts"]
            for action in ["compare","recognize","review"]:
                assert (await client.post(URL+"/"+action,json=COMPARE)).status_code==403
            assert (await client.get(URL+"/trials/"+REQUEST["id"])).status_code==403
        assert not calls and not cache.items
        async with maker() as db:
            assert not (await db.scalars(select(AdminOperationLog))).all()


@pytest.mark.asyncio
async def test_dedicated_asr_not_business(studio):
    client,maker=studio
    with trial_fakes() as (calls,_):
        r=await client.post(URL+"/recognize",json=REQUEST)
        assert r.headers["cache-control"]=="private, no-store"
        assert r.json()["data"]["result"]["text"]=="合成测试短句"
        assert r.json()["data"]["result"]["cues"][0]["volume"]==12
        assert (await client.get(URL)).json()["data"]["recognition"]
        assert (await client.post(URL+"/recognize",json=REQUEST)).json()["code"]
        assert calls==["asr"]
        async with maker() as db:
            usage=(await db.scalars(select(VoiceUsage))).one()
            assert usage.testing and usage.kind=="asr" and usage.quantity==300
            pub=(await svc.state(db)).candidate
            evidence=await svc.verification(db,pub,"wechat")
            assert evidence.asr==pub.asr and not evidence.input_passed
            assert "合成测试短句" not in str((await db.scalars(select(svc.AdminConfig.config_value))).all())
            assert "合成测试短句" not in str((await db.scalars(select(AdminOperationLog.after_value))).all())


@pytest.mark.asyncio
async def test_blind_replay_and_review(studio):
    client,maker=studio
    with trial_fakes() as (calls,cache):
        response=await client.post(URL+"/compare",json=COMPARE)
        p=response.json()["data"]
        assert set(p)=={"id","kind","text","clips"} and list(p["clips"])==list("ABCDEFGHI")
        assert calls==["call","natural","gentle","comforting","happy","playful","cute","shy","sleepy"]
        async with maker() as db:
            entries=list(await db.scalars(select(VoiceUsage)))
            assert len(entries)==9 and all(i.testing for i in entries)
            assert sum(i.kind=="tts" for i in entries)==8
        assert not (await client.get(URL)).json()["data"]["baseline"]
        assert (await client.post(URL+"/compare",json=COMPARE)).json()["code"]
        restore=URL+"/trials/"+p["id"]
        assert (await client.get(restore)).json()["data"]==p
        assert (await client.get(restore,headers={"Authorization":"Bearer tech_ops"})).json()["code"]
        async with maker() as db:
            record=await svc.read_proof(db,trials.trial_key(ADMIN,p["id"]))
            assert "clips" not in record
            keys=record["keys"]
        votes=ratings(keys)
        for letter,name in keys.items():
            if name=="happy":
                votes[letter]["tone"]="natural"
            if name=="shy":
                votes[letter]["same"]="no"
            if name=="cute":
                votes[letter]["quality"]="instruction"
            if name=="playful":
                votes[letter]["preference"]="dislike"
        review={"id":p["id"],"votes":votes}
        for change in ({"votes":{}},{"key":"forged"},{"passed":True}):
            assert (await client.post(URL+"/review",json=review|change)).json()["code"]
        response=await client.post(URL+"/review",json=review)
        decision=response.json()["data"]["decision"]
        assert decision["standard"]
        assert not decision["results"]["happy"]["effective"]
        assert not decision["results"]["shy"]["same"]
        assert not decision["results"]["cute"]["passed"]
        assert not decision["results"]["playful"]["passed"]
        assert (await client.post(URL+"/review",json=review)).json()["code"]
        assert (await client.get(restore)).json()["data"]["review"]["decision"]==decision
        assert len(calls)==9
        async with maker() as db:
            pub=(await svc.state(db)).live
            v=await svc.verification(db,pub,"wechat")
            assert v.voice==pub.voice and v.tts==pub.tts and not v.output_passed
            assert v.styles=={"gentle","comforting","sleepy"}
            for model in (ConversationLog,ChatVoiceMessage):
                assert not await db.scalar(select(func.count()).select_from(model))
        await post(client,"draft",config=settings(False,False)|{"enhancements":["happy"]})
        assert not (await post(client,"test",revision=1))["passed"]
        cache.items.clear()
        assert (await client.get(restore)).json()["code"] and len(calls)==9
        assert (await client.post(URL+"/compare",json=COMPARE|{"revision":1})).json()["code"]
        assert len(calls)==9


@pytest.mark.asyncio
@pytest.mark.parametrize("change",["revision","credential","voice"])
async def test_stale_review_cannot_activate(studio,monkeypatch,change):
    client,maker=studio
    with trial_fakes() as (calls,_):
        p=(await client.post(URL+"/compare",json=COMPARE|{"style":"gentle"})).json()["data"]
        assert len(p["clips"])==3 and len(calls)==3
        async with maker.begin() as db:
            keys=(await svc.read_proof(db,trials.trial_key(ADMIN,p["id"])))["keys"]
            if change=="voice":
                live=await db.scalar(select(svc.AdminConfig).where(
                    svc.AdminConfig.config_key==VOICE_CALL_CONFIG_KEY,svc.AdminConfig.is_draft.is_(False)))
                live.version+=1
        if change=="credential":
            monkeypatch.setenv("DOUBAO_CHAT_TTS_ACCESS_KEY","newer")
        if change=="revision":
            await post(client,"draft",config=settings(False,False))
        assert (await client.post(URL+"/review",json=dict(id=p["id"],votes=ratings(keys)))).json()["code"]
        assert not (await client.get(URL)).json()["data"]["baseline"]


@pytest.mark.asyncio
async def test_no_retry_after_error(studio):
    client,maker=studio
    with trial_fakes(), patch.object(samples,"generate",side_effect=TimeoutError("sensitive")) as generate:
        for _ in range(2):
            response=await client.post(URL+"/compare",json=COMPARE)
            assert response.json()["code"] and "sensitive" not in response.text
        assert generate.await_count==1
        assert not (await client.get(URL)).json()["data"]["baseline"]


@pytest.mark.asyncio
async def test_preset_asr_frames(monkeypatch):
    async def fake(self,frames,draft_ref,*,testing,record_usage):
        packets=[v async for v in frames]
        assert testing is True and isinstance(packets.pop(),End)
        assert sha256(b"".join(packets)).hexdigest()==samples.ASR_HASH
        usage=Usage("test",draft_ref,True,None,"success",4700)
        await record_usage(usage)
        return Recognition(usage,"今天天气很好。我们去公园散步。等我。",
                           (Cue(1,0,4000,None,None,None,None),),final_received=True)
    monkeypatch.setattr(samples.StreamingASR,"recognize",fake)
    monkeypatch.setattr(asyncio,"sleep",AsyncMock())
    result=await samples.recognize(SimpleNamespace(name=svc.ChatVoiceConfig.model_fields["asr_resource"].default))
    assert result["passed"] and result["cues"][0]["emotion"] is None


@pytest.mark.asyncio
async def test_fixed_call_no_context(studio,monkeypatch):
    _,maker=studio
    calls=[]
    class Probe:
        def __init__(self,*,call_id,config,purpose):
            assert set(config)=={"voice","s2s"} and purpose=="admin_test"
            self.events=iter([SimpleNamespace(kind="tts_audio",reply_id="r",payload=b"\x10\0"*24000),
                              SimpleNamespace(kind="tts_finished",reply_id="r")])
        async def inject_context(self,persona,context):
            assert persona=="管理端专用试听" and context==""
        async def create_connection(self,*,secret):
            assert secret=="fake"
        async def start_session(self):
            pass
        async def say_hello(self,text):
            calls.append(text)
        async def receive_event(self):
            return next(self.events)
        async def finish_session(self):
            calls.append("closed")
    monkeypatch.setenv("DOUBAO_S2S_APP_ID","fake")
    monkeypatch.setenv("DOUBAO_S2S_ACCESS_KEY","fake")
    monkeypatch.setattr(samples,"VoiceProviderAdapter",Probe)
    async with maker() as db:
        pub=(await svc.state(db)).candidate
        snapshot=await samples.call_config(db,pub.voice)
        meta,pcm=await samples.generate("chat","call",snapshot,pub.voice,pub.tts)
    assert meta["duration_ms"]==1000 and samples.listening_wav("call",pcm)[:4]==b"RIFF"
    assert calls==["好呀，那我就陪你聊一会儿。你想从哪里说起？","closed"]
