"""STEP-022 使用可控时间、并发完成顺序、替身请求和真实 MP3 解码。"""
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.models import ChatGroupAttempt
from backend.services import chat_lifecycle as life, chat_voice_synthesis as synth, chat_voice_admin as admin
from backend.services.chat_voice_arrangement import Arrangement,Item
from backend.services.chat_voice_decision import authorize
from backend.services.chat_voice_capabilities import STANDARD,EXPRESSIVE
from backend.services.chat_voice_reply import inspect_reply
from backend.services.chat_voice_processing import record
from backend.services.chat_voice_storage import VoiceStorage
from backend.services.chat_voice_tts import Synthesis
from backend.services.chat_voice_listening import apply_listening,Source
from tests.test_chat_voice_tts import published,credentials,cap,verified,fixture_audio,Capture,complete
from tests.test_chat_voice_storage import Bucket
from tests.test_chat_voice_arrangement import setup,reviewed
from tests.test_chat_voice_admission import case
from tests.test_chat_voice_decision import mysql,submit,prepare
from tests.test_chat_voice_reply import response

pytestmark = pytest.mark.asyncio
NOW = datetime(2026,12,19,10)
HAPPY = Item("voice","太好了！","happy")
REMIND = Item("text","明天记得确认。")
COMFORT = Item("voice","放轻松。","comforting")


class Clock:
    def __init__(self):
        self.seconds = 0.

    def __call__(self):
        return NOW+timedelta(seconds=self.seconds)


class Provider:
    def __init__(self,*results):
        self.results = list(results)
        self.calls = []

    async def synthesize(self,cap,text,style,timeout):
        model = EXPRESSIVE if style in cap.styles else STANDARD
        self.calls.append((cap.voice,model,text,style,timeout))
        value = self.results.pop(0)
        if callable(value):
            value = await value()
        success = type(value) is int
        return Synthesis(str(uuid4()),NOW,100,style,model,"success" if success else value,
                         value!="timeout_unknown",20000000 if success else 400,8,
                         value if success else None,b"fake-verified" if success else None)


def local(cap,*items,remain=180):
    ctx,_,d = setup("太好了！")
    ctx = replace(ctx,turn=replace(ctx.turn,capability=cap))
    a = SimpleNamespace(plan=ctx,handle=SimpleNamespace(deadline_at=NOW+timedelta(seconds=remain)),decision=d,
         arrangement=Arrangement("processed","accepted",items),guard=AsyncMock(return_value=(cap,None)),
         reserve=AsyncMock(),claim=AsyncMock(),meter=AsyncMock(),seal=AsyncMock())
    return a


async def run(a,client,clock=None,**kw):
    return await synth.synthesize(a,client=client,storage=VoiceStorage(Bucket(),"test"),clock=clock or Clock(),
                                  timer=lambda:0,**kw)


@pytest.mark.parametrize("durations,expected",[
    ([2000],[2000]),([30000],[30000]),([30001],[None]),([30000,30000],[30000,30000]),
    ([30000,20000,10001],[30000,20000,None]),([30000,20000,11000,5000],[30000,20000,None,5000])])
async def test_millisecond_totals_in_plan_order(cap,durations,expected):
    a = local(cap,*[HAPPY]*len(durations))
    clips = await run(a,Provider(*durations))
    assert [c.duration_ms if c.audio else None for c in clips]==expected
    assert [c.position for c in clips]==list(range(1,len(durations)+1))


async def test_reversed_completion_and_speech_only(cap):
    other = asyncio.Event()
    async def first():
        await other.wait()
        return 1234
    async def last():
        other.set()
        return 9876
    p = Provider(first,last)
    clips = await run(local(cap,HAPPY,REMIND,COMFORT),p)
    assert [(c.reason,c.duration_ms) for c in clips]==[("success",1234),("text",None),("success",9876)]
    assert [row[:4] for row in p.calls]==[(cap.voice,EXPRESSIVE,"太好了！","happy"),
                                          (cap.voice,EXPRESSIVE,"放轻松。","comforting")]


@pytest.mark.parametrize("outcome",["enhancement_unavailable","style_unsupported","incomplete_audio",
                                    "silent","undecodable","invalid_format"])
@pytest.mark.parametrize("second",[1280,"undecodable"])
async def test_one_same_voice_standard_only_after_explicit_end(cap,outcome,second):
    p = Provider(outcome,second)
    a = local(cap,HAPPY)
    clips = await run(a,p)
    assert [row[:3] for row in p.calls]==[(cap.voice,EXPRESSIVE,HAPPY.content),(cap.voice,STANDARD,HAPPY.content)]
    assert bool(clips[0].audio)==(second==1280)
    assert a.guard.await_count==a.meter.await_count==2


@pytest.mark.parametrize("response",["safety_rejected","timeout_unknown","authorization_failed","provider_error",
                                    "missing_end",31000])
async def test_no_retry_even_when_voice_only(cap,response):
    p = Provider(response)
    assert not (await run(local(cap,HAPPY),p))[0].audio
    assert len(p.calls)==1


async def test_budget_reserves_commit_and_late_reply_sealed(cap):
    for remaining,expected in [(5,0),(6,1),(17,12),(180,12)]:
        p = Provider(2000)
        clips = await run(local(cap,HAPPY,remain=remaining),p)
        assert [x[-1] for x in p.calls]==([expected] if expected else [])
        assert bool(clips[0].audio)==bool(expected)
    clock = Clock()
    done = asyncio.Event()
    async def downgrade():
        clock.seconds = 9
        return "style_unsupported"
    async def retry():
        done.set()
        return 1000
    async def delayed():
        await done.wait()
        clock.seconds = 12.001
        return 2000
    # 等待第一项开始降级后再推进其他请求。
    a = local(cap,*([HAPPY]*5),remain=17)
    p = Provider(downgrade,retry,2000,3000,4000,delayed)
    clips = await run(a,p,clock)
    assert [r[-1] for r in p.calls]==[12,3,3,3,3,3] and len(clips)==5
    assert not clips[-1].audio and clips[-1].reason=="late" and a.seal.await_count==1
    assert a.meter.await_count==6


async def test_real_decode_misread_and_revocation_before_standard(cap):
    mp3 = fixture_audio("sine=frequency=440")
    wire = Capture(complete(mp3))
    clip, = await run(local(cap,HAPPY),wire.api)
    assert clip.reason=="success" and 300<=clip.duration_ms<420 and clip.audio.byte_size==len(mp3)
    a = local(cap,HAPPY)
    result, = await run(a,Provider(1000),misread=lambda n,r:True)
    assert result.reason=="misread" and not result.audio
    a = local(cap,HAPPY)
    a.guard.side_effect = [(cap,None),(None,"authorization_lost")]
    p = Provider("silent")
    result, = await run(a,p)
    assert result.reason=="authorization_lost" and len(p.calls)==1 and not result.audio


async def attempt_for(case,cap,published,monkeypatch,*,items=(HAPPY,),body="我面试过了",kind="auto",raw=None):
    handle,ctx = await prepare(case,await submit(case,body))
    ctx = replace(ctx,turn=replace(ctx.turn,terminal="desktop_chrome",capability=cap))
    async with case[0].begin() as db:
        row = await db.get(ChatGroupAttempt,handle.generation_id)
        row.playback={"terminal":"desktop_chrome","can_play":True}
    checked = inspect_reply(raw or response(*(i.content for i in items),voice_request=kind))
    decision = await authorize(case[0],handle,ctx,checked,safe=True)
    monkeypatch.setattr(admin,"environment",lambda:"test")
    monkeypatch.setattr(admin,"state",AsyncMock(return_value=SimpleNamespace(live=published)))
    monkeypatch.setattr(admin,"evidence_set",AsyncMock(return_value=({"desktop_chrome":verified(published)},{})))
    selection = Arrangement("processed","accepted",items,
        tuple((t.ref,t.draft_positions) for t in decision.targets.items if t.matched))
    await record(case[0],handle,decision.permission,dict(path="voice",reason="returned",calls=1))
    await record(case[0],handle,decision.permission,selection.record(),stage="arrangement")
    return synth.Attempt(case[0],handle,ctx,decision,selection)


async def restrict(case,a):
    source = a.plan.turn.inputs[0]
    async with case[0].begin() as db:
        await life.lock_user(db,1)
        await apply_listening(db,1,a.plan.turn.group_id,"disable",
            Source(source.id,source.origin.order,datetime.utcnow(),"h5",(0,len(source.body))),now=datetime.utcnow())


@mysql
async def test_racing_claim_and_new_generation_after_charge(case,cap,published,monkeypatch):
    a = await attempt_for(case,cap,published,monkeypatch)
    p = Provider(2200)
    results = await asyncio.gather(*(synth.synthesize(a,client=p,storage=case[1]) for _ in range(2)),
                                   return_exceptions=True)
    assert sum(isinstance(v,life.LostOwnership) for v in results)==1 and len(p.calls)==1
    async with case[0]() as db:
        stage = (await db.get(ChatGroupAttempt,a.handle.generation_id)).delivery["synthesis"]
    assert stage["state"]=="sealed" and stage["results"][0]["duration_ms"]==2200
    assert stage["calls"]["1.1"]["billed_chars"]==8 and HAPPY.content not in str(stage)
    async def interrupt():
        await submit(case,"新输入")
        return "silent"
    a = await attempt_for(case,cap,published,monkeypatch)
    p = Provider(interrupt)
    with pytest.raises(life.LostOwnership):
        await synth.synthesize(a,client=p,storage=case[1])
    async with case[0]() as db:
        stage = (await db.get(ChatGroupAttempt,a.handle.generation_id)).delivery["synthesis"]
    assert len(p.calls)==1 and stage["calls"]["1.1"]["outcome"]=="silent"


@mysql
@pytest.mark.parametrize("event,expected",[("off","reply_closed"),("ban","restricted"),("lost","authorization_lost")])
async def test_no_outbound_after_permission_change(case,cap,published,monkeypatch,event,expected):
    a = await attempt_for(case,cap,published,monkeypatch)
    if event=="off":
        admin.state.return_value.live = replace(published,config=published.config.model_copy(update={"terminals":{}}))
    elif event=="lost":
        changed = replace(published,voice=replace(published.voice,voice_version="v2"))
        admin.state.return_value.live=changed
        admin.evidence_set.return_value=({"desktop_chrome":verified(changed)}, {})
    else:
        await restrict(case,a)
    p = Provider()
    result, = await synth.synthesize(a,client=p,storage=case[1])
    assert not p.calls and result.reason==expected and not result.audio



async def test_provider_disregarding_cancellation_cannot_replace_sealed_result(cap):
    wake = asyncio.Event()
    finished = asyncio.Event()
    async def delayed():
        try:
            await wake.wait()
        except asyncio.CancelledError:
            await wake.wait()
        finished.set()
        return 1200
    a = local(cap,HAPPY,remain=5.04)
    p = Provider(delayed)
    result, = await asyncio.wait_for(run(a,p),timeout=.5)
    assert result.reason=="timeout_unknown" and not result.audio
    wake.set()
    await asyncio.wait_for(finished.wait(),timeout=.5)
    await asyncio.sleep(0)
    assert a.reserve.await_count==0 and a.seal.await_count==1 and len(p.calls)==1
