"""STEP-023 隔离 MySQL 整轮提交，不请求真实供应商。"""
from dataclasses import replace
from datetime import datetime,timedelta
from unittest.mock import AsyncMock,Mock
from uuid import uuid4

import pytest
from sqlalchemy import select,func
from sqlalchemy.ext.asyncio import AsyncSession,async_sessionmaker

from backend.models import ChatGroupAttempt,ChatVoiceMessage as Media,ConversationLog as Log
from backend.models.chat_lifecycle import ChatGeneration,ChatLifecycleEffect
from backend.services import chat_lifecycle as life, chat_voice_admin as admin, chat_voice_synthesis as synth
from backend.services.chat_voice_arrangement import Item,prepare_delivery
from backend.services.chat_voice_decision import authorize
from backend.services.chat_voice_delivery import Delivery,prepare
from backend.services.chat_voice_processing import record
from backend.services.chat_voice_reply import inspect_reply
from tests.test_chat_voice_synthesis import (attempt_for,case,Provider,credentials,cap,published,
    HAPPY,COMFORT,REMIND,restrict,verified)
from tests.test_chat_voice_admission import eligibility
from tests.test_chat_voice_decision import mysql,submit,prepare as start
from tests.test_chat_voice_reply import response
from tests.test_chat_voice_history import fixture,read,LINE

pytestmark = [pytest.mark.asyncio,mysql]
SPEECH = Item("voice","晚安","natural")
SAFE = AsyncMock(return_value=(True,""))


async def commit(delivery, *, sessions=None, callback=None,**kwargs):
    a = delivery.attempt
    return await life.commit_success(a.handle,str(uuid4()),messages=a.arrangement.items,
        emotion={"label":"开心","confidence":.8},round_id=str(uuid4()),sessions=sessions or a.sessions,
        delivery=delivery,on_success=callback,**kwargs)


async def check(case,a,expected,*,history=0):
    async with case[0]() as db:
        generation = await db.get(ChatGeneration,a.handle.generation_id)
        data = (await db.get(ChatGroupAttempt,a.handle.generation_id)).delivery
        effects = list(await db.scalars(select(ChatLifecycleEffect.effect_kind).where(
            ChatLifecycleEffect.owner_id==a.handle.generation_id)))
        assert generation.state==("success" if expected else "failed")
        replies = list(await db.scalars(select(Log).where(Log.user_id==1,Log.role=="assistant")
                                        .order_by(Log.sort_seq)))
        rows = replies[history:]
        assert [m.message_type for m in rows]==expected
        if not expected:
            assert not effects and "final" not in data
            return data
        assert [r.content for r in rows]==[m.content for m in a.arrangement.items]
        assert [r.sort_seq for r in rows]==list(range(rows[0].sort_seq,rows[0].sort_seq+len(expected)))
        assert all(m.reply_is_read is False and m.round_id==generation.round_id for m in rows)
        assert sorted(effects)==["post_success","step6"]
        assert [m["message_id"] for m in data["final"]["items"]]==[r.id for r in rows]
        media = list(await db.scalars(select(Media).where(Media.role=="assistant",
                                        Media.conversation_id.in_([r.id for r in rows]))))
        assert {m.conversation_id for m in media}=={r.id for r in rows if r.message_type=="voice"}
        assert all(m.object_key in case[1].bucket.data and m.heard_at is None for m in media)
        assert not (await life.read_resend_eligibility(db,1))["can_resend"]
    return data


@pytest.mark.parametrize("durations,expected",[
    ([1000,"timeout_unknown",1000],["voice","text","text","voice"]),
    (["provider_error"]*3,["text"]*4),([30000,30000,2000],["voice","text","voice","text"])])
async def test_mixed_one_commit_replay_and_ack_loss(case,cap,published,monkeypatch,durations,expected):
    a = await attempt_for(case,cap,published,monkeypatch,items=(HAPPY,REMIND,COMFORT,SPEECH))
    # 不以并发完成顺序分配失败位置。
    p = Provider()
    async def provider(c,t,s,timeout):
        duration = dict(zip([HAPPY.content,COMFORT.content,SPEECH.content],durations))[t]
        p.results.append(duration)
        return await p.synthesize(c,t,s,timeout)
    clips = await synth.synthesize(a,client=Mock(synthesize=provider),storage=case[1])
    delivery = Delivery(a,None,clips,True)
    class LostAck(AsyncSession):
        async def commit(self):
            success = any(isinstance(o,ChatGeneration) and o.state=="success" for o in self.identity_map.values())
            await super().commit()
            if success:
                raise ConnectionError("lost_ack")
    sessions = async_sessionmaker(case[0].kw["bind"],class_=LostAck,expire_on_commit=False)
    cb = Mock()
    assert await commit(delivery,sessions=sessions,callback=cb)=="success"
    assert await commit(delivery,callback=cb)=="success"
    cb.assert_called_once()
    data = await check(case,a,expected)
    assert data["final"]["items"][1]["fallback"] is None and len(p.calls)==3
    assert len(data["synthesis"]["calls"])==3
    assert all(ref["state"]=="cleanup_pending" for ref in data["synthesis"]["assets"].values())


@pytest.mark.parametrize("change",["late_ban","closed","bad_storage","forged","no_audio","duplicate","unsafe","safety","ok"])
async def test_only_voice_technical_or_no_delivery(case,cap,published,monkeypatch,change):
    a = await attempt_for(case,cap,published,monkeypatch,body="只发语音",kind="voice_only",items=(HAPPY,SPEECH,COMFORT))
    if change=="bad_storage":
        case[1].bucket.acl="public"
    p = Provider(*(["safety_rejected"]*3 if change=="safety" else [1000]*3))
    clips = await synth.synthesize(a,client=p,storage=case[1])
    expected = []
    if change=="late_ban":
        await restrict(case,a)
    if change=="closed":
        admin.state.return_value.live=replace(published,config=published.config.model_copy(update={"terminals":{}}))
    if change=="forged":
        clips = (replace(clips[0],reason="unknown",audio=None),*clips[1:])
    if change=="no_audio":
        clips = (replace(clips[0],audio=None),*clips[1:])
    if change=="duplicate":
        clips = (clips[0],clips[0],clips[-1])
    if change in ("closed","bad_storage"):
        expected=["text"]*3
    if change=="ok":
        expected=["voice"]*3
    delivery = Delivery(a,None,clips,change!="unsafe")
    assert await commit(delivery)==("success" if expected else "failed")
    data = await check(case,a,expected)
    if not expected:
        assert data["failure"]==("conflict" if change=="late_ban" else
            "content_blocked" if change in ("unsafe","safety") else "invalid_delivery")
    else:
        assert data["final"]["voice_satisfied"]==(change=="ok")
    assert all(r["state"]=="cleanup_pending" for r in data["synthesis"]["assets"].values())


@pytest.mark.parametrize("merge",[False,True])
async def test_per_target_delivery_ids_and_degradation(case,cap,published,monkeypatch,merge):
    body = "用语音说早安和晚安"
    items = ((Item("voice","早安，晚安","happy"),) if merge else
             (Item("voice","早安","happy"),Item("voice","晚安","natural"),REMIND))
    handle,ctx = await start(case,await submit(case,body))
    ctx=replace(ctx,turn=replace(ctx.turn,capability=cap,terminal="desktop_chrome"))
    async with case[0].begin() as db:
        row = await db.get(ChatGroupAttempt,handle.generation_id)
        row.playback={"terminal":"desktop_chrome","can_play":True}
    monkeypatch.setattr(synth,"current_capability",AsyncMock(return_value=cap))
    src = dict(kind="requested",message_id=ctx.turn.inputs[0].id,span=[4,6],draft_positions=[1])
    checked = inspect_reply(response(*(m.content for m in items),voice_request="prefer_voice",
        voice_targets=[src,dict(src,span=[7,9],draft_positions=[1 if merge else 2])]))
    decision = await authorize(case[0],handle,ctx,checked,safe=True)
    from backend.services.chat_voice_arrangement import Arrangement
    selection = Arrangement("processed","accepted",items,tuple((t.ref,t.draft_positions) for t in decision.targets.items))
    await record(case[0],handle,decision.permission,dict(path="voice",reason="returned",calls=1))
    await record(case[0],handle,decision.permission,selection.record(),stage="arrangement")
    a = synth.Attempt(case[0],handle,ctx,decision,selection)
    async def provider(c,t,s,timeout):
        return await Provider("timeout_unknown" if t=="晚安" else 1200).synthesize(c,t,s,timeout)
    clips = await synth.synthesize(a,client=Mock(synthesize=provider),storage=case[1])
    assert await commit(Delivery(a,checked,clips,True))=="success"
    data = await check(case,a,["voice"] if merge else ["voice","text","text"])
    result=data["final"]
    assert result["voice_satisfied"]==merge and result["complete_targets"]==(2 if merge else 1)
    first,second=result["targets"]
    assert (first["message_ids"]==second["message_ids"])==merge and first["complete"]
    assert second["complete"]==merge
    if not merge:
        assert [m["fallback"] for m in result["items"]]==[None,"timeout_unknown",None]


@pytest.mark.parametrize("event",["before_tts","before_commit","d3"])
async def test_missing_history_prohibits_emission_even_if_previous_audio_valid(case,cap,monkeypatch,event):
    handle,ctx,src = await fixture(case)
    ctx=replace(ctx,turn=replace(ctx.turn,capability=replace(cap,reply_reason="reply_closed") if event=="d3" else cap))
    checked = read(ctx,src)
    d = await authorize(case[0],handle,ctx,checked,safe=True)
    selection=await prepare_delivery(case[0],handle,ctx,checked,d,{},SAFE)
    a = synth.Attempt(case[0],handle,ctx,d,selection)
    monkeypatch.setattr(synth,"current_capability",AsyncMock(return_value=cap))
    async def invalidate():
        async with case[0].begin() as db:
            (await db.get(Log,src.id)).content="[消息已删除]"
    if event=="before_tts":
        await invalidate()
    p=Provider(1100)
    clips=await synth.synthesize(a,client=p,storage=case[1]) if event!="d3" else ()
    if event!="before_tts":
        await invalidate()
    assert await commit(Delivery(a,checked,clips,True))=="failed"
    data=await check(case,a,[],history=1)
    assert data["failure"]=="history_unresolved" and len(p.calls)==int(event=="before_commit")
    if event=="before_commit":
        assert data["synthesis"]["assets"]["1"]["state"]=="cleanup_pending"


@pytest.mark.parametrize("input_kind",["text","voice","mixed"])
async def test_three_inputs_cross_three_outputs(case,cap,monkeypatch,input_kind):
    monkeypatch.setattr(synth,"current_capability",AsyncMock(return_value=cap))
    count = 0
    for expected in (["text"],["voice"],["voice","text"]):
        if input_kind=="mixed":
            await submit(case,"上一条语音",voice=True)
        ad = await submit(case,"我面试过了",voice=input_kind=="voice")
        h,ctx = await start(case,ad)
        ctx=replace(ctx,turn=replace(ctx.turn,capability=cap))
        assert [m.message_type for m in ctx.turn.inputs]==(["voice","text"] if input_kind=="mixed" else [input_kind])
        checked=inspect_reply(response("太好了！",voice_request="auto",reply_mode="text" if expected==["text"] else "voice",
                                       need_voice_processing=False))
        if len(expected)==2:
            checked=inspect_reply(response(HAPPY.content,REMIND.content,voice_request="auto"))
        d = await authorize(case[0],h,ctx,checked,safe=True)
        from backend.services import chat_voice_processing as proc
        from tests.test_chat_voice_arrangement import packed,voice,text
        async def mocked(*args,**kwargs):
            result=proc.Processing("voice","returned",1,packed(voice(HAPPY.content,"happy"),text(REMIND.content))) if len(expected)==2 else proc.Processing("skip","direct" if expected==["voice"] else "not_sampled")
            await record(case[0],h,d.permission,result.record())
            return result
        monkeypatch.setattr(proc,"run",mocked)
        arr=await prepare_delivery(case[0],h,ctx,checked,d,{},SAFE)
        monkeypatch.setattr(synth,"ChatTTS",lambda:Provider(2000))
        delivery = await prepare(case[0],h,ctx,checked,d,arr,SAFE)
        assert await commit(delivery)=="success"
        await check(case,delivery.attempt,expected,history=count)
        count+=len(expected)



@pytest.mark.parametrize("durations,expected",[
    ((900,"timeout_unknown",900),["voice","text","voice"]),
    ((30000,20000,11000,5000),["voice","voice","text","voice"])])
async def test_d3_only_failed_positions_and_total(case,cap,published,monkeypatch,durations,expected):
    items = tuple(Item("voice",word,"natural") for word in ("第一句","第二句","第三句","第四句")[:len(expected)])
    a = await attempt_for(case,cap,published,monkeypatch,body="只发语音",kind="voice_only",items=items)
    async def provider(c,t,s,timeout):
        return await Provider(next(ms for m,ms in zip(items,durations) if m.content==t)).synthesize(c,t,s,timeout)
    clips = await synth.synthesize(a,client=Mock(synthesize=provider),storage=case[1])
    assert await commit(Delivery(a,None,clips,True))=="success"
    data=await check(case,a,expected)
    assert not data["final"]["voice_satisfied"]
    assert [bool(i["fallback"]) for i in data["final"]["items"]]==[m=="text" for m in expected]
    assert sum(i["duration_ms"] or 0 for i in data["final"]["items"])==(1800 if len(expected)==3 else 55000)


async def test_permission_and_listening_changes_before_sending(case,cap,monkeypatch):
    from backend.services import step5_5_service as polishing
    from tests.test_chat_voice_listening import at
    from tests.test_chat_voice_decision import state
    monkeypatch.setattr(polishing.admin_config_service,"get_active_config",AsyncMock(return_value=False))
    monkeypatch.setattr(synth,"current_capability",AsyncMock(return_value=cap))
    client=Provider(1000,1100)
    monkeypatch.setattr(synth,"ChatTTS",lambda:client)
    for count,(body,request,reason,action,minute,expected) in enumerate([
        ("语音也可以","auto","reply_closed","keep",0,"text"),
        ("请发语音","prefer_voice","reply_closed","keep",0,"text"),
        ("只发语音","voice_only","voice_unverified","keep",0,"text"),
        ("我在开会，接下来别发语音","auto",None,"disable",0,"text"),
        ("聊工作","auto",None,"keep",15,"text"),
        ("现在能听了","auto",None,"bad_restore",16,"text"),
        ("我回来了","auto",None,"keep",30,"voice"),
        ("不便听语音","auto",None,"disable",31,"text"),
        ("可以听了，发语音吧","prefer_voice",None,"restore",32,"voice")]):
        h,ctx=await start(case,await submit(case,body,minute))
        ctx=replace(ctx,turn=replace(ctx.turn,capability=replace(cap,reply_reason=reason)))
        extra={}
        if action!="keep":
            extra.update(listening_state_action="restore" if action=="bad_restore" else action,
                         trigger_message_id=ctx.turn.inputs[0].id,
                         trigger_span=[0,len(body)+(20 if action=="bad_restore" else 0)])
            if action=="disable":
                extra["time_kind"]="default"
        checked=inspect_reply(response("我在呢",voice_request=request,reply_mode="text" if count==0 else "voice",
                                       need_voice_processing=False,**extra))
        d=await authorize(case[0],h,ctx,checked,safe=True,clock=lambda:at(10,minute))
        assert (await state(case,at(10,minute))).restricted==(count in (3,4,5,7))
        arr=await prepare_delivery(case[0],h,ctx,checked,d,{},SAFE)
        delivery=await prepare(case[0],h,ctx,checked,d,arr,SAFE)
        assert await commit(delivery)=="success"
        data=await check(case,delivery.attempt,[expected],history=count)
        assert data["final"]["items"][0]["fallback"]==(reason if count in (1,2) else None)
        assert data["final"]["listening_unconfirmed"]==(action=="bad_restore")
    assert len(client.calls)==2
