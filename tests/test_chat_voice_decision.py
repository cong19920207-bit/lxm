"""Step5 原文 → 来源和原文校验 → 账号状态 → 有效代许可。无外部调用。"""
from dataclasses import replace
from datetime import timedelta
import os
from uuid import uuid4

import pytest
from sqlalchemy import select, func

from backend.models import ChatGroupAttempt, ChatVoiceListening as Event, ConversationLog as Log
from backend.models.chat_lifecycle import ChatGeneration, ChatGenerationMessage as Member
from backend.services import chat_lifecycle as life, chat_service
from backend.services.chat_voice_capabilities import Capabilities
from backend.services.chat_voice_context import VoicePlan, load_turn
from backend.services.chat_voice_decision import authorize, verify_action
from backend.services.chat_voice_listening import read_listening
from backend.services.chat_voice_origin import H5Submission
from backend.services.chat_voice_reply import inspect_reply
from tests.chat_voice_prompt_support import synthetic_context
from tests.test_chat_voice_admission import case, eligibility, recording, retry, running, success, terminate
from tests.test_chat_voice_listening import at
from tests.test_chat_voice_reply import response, plan

mysql = pytest.mark.skipif(os.getenv("CHAT_VOICE_MYSQL")!="1",reason="isolated MySQL opt in")


def check(items, action="disable", index=0, span=None, time_kind="default", time_index=None,
          time_span=None, **kw):
    args = dict(listening_state_action=action,voice_request="text_only",reply_mode="text")
    if action!="keep":
        args.update(trigger_message_id=items[index].id,trigger_span=span or [0,len(items[index].body)])
    if action=="disable":
        args["time_kind"] = time_kind
        if time_index is not None:
            timed = items[time_index]
            args.update(time_message_id=timed.id,time_span=time_span or [0,len(timed.body)])
    args.update(kw)
    return inspect_reply(response("明天再说呀",**args))


def evidence(*bodies,**kw):
    items = plan(*bodies).turn.inputs
    return verify_action({m.id:m for m in items},check(items,**kw))


@pytest.mark.parametrize("sentence,action",[
    ("开会不方便打字","disable"),("她让我发语音","disable"),("说句晚安","restore"),
    ("她说可以听了","restore"),("他说，能听了","restore"),("这条请打字","disable"),
    ("用语音读『不要发语音』","disable"),("我昨天开会不方便听","disable"),
    ("十分钟","disable"),("这条不要发语音","disable"),("现在不能听","restore"),
    ("如果我不方便听","disable"),("可以听了吗？","restore"),("这条还是打字吧","disable")])
def test_no_ambient_or_quoted_authority(sentence,action):
    assert evidence(sentence,action=action)[0] is None


def test_spans_timing_order_and_last_change():
    assert evidence("不方便听",span=[0,24])[0] is None
    assert evidence("现在不能听",action="restore",span=[3,5])[0] is None
    assert evidence("别发语音","现在可以听了")[0] is None
    assert evidence("别发语音，现在可以听了",span=[0,4])[0] is None
    assert evidence("别发语音，现在可以听了",action="restore",span=[5,11])[0]
    assert evidence("别发语音","现在可以听了",action="restore",index=1)[0]
    assert evidence("别发语音","『两个小时』",time_index=1,time_kind="duration",time_span=[1,5])[1] is None
    assert evidence("十分钟","别发语音",index=1,time_index=0,time_kind="duration")[1] is None
    assert evidence("别发语音","电影有两个小时",time_index=1,time_kind="duration",time_span=[3,7])[1] is None
    assert evidence("别发语音","电影有两个小时",time_index=1,time_kind="duration")[1] is None
    assert evidence("十二小时别发语音",time_index=0,time_kind="duration",time_span=[1,4])[1] is None
    assert evidence("🙋两个小时别发语音",span=[5,9],time_index=0,time_kind="duration",
                    time_span=[1,5])[1].duration==timedelta(hours=2)
    assert evidence("三十个小时别发语音",time_index=0,time_kind="duration")[1].duration==timedelta(hours=30)


async def submit(case, body, minute=0, *, voice=False, channel="h5", when=None):
    key = str(uuid4())
    data = dict(voice_draft_id=(await recording(case,key,body)).draft_id) if voice else dict(content=body)
    async with case[0]() as db:
        result = await chat_service.submit(1,db,"send",key,None,channel=channel,
                    submission_origin=H5Submission(1,key) if channel=="h5" else None,**data)
    async with case[0].begin() as db:
        gen = await db.get(ChatGeneration,result.generation_id)
        gen.accepted_at = when or at(10,minute)
    return result


async def prepare(case, admission, *, usable=True):
    sessions = case[0]
    handle = await running(case,admission)
    async with sessions() as db:
        rows = (await db.execute(select(Log,Member.ordinal).join(Member,Member.conversation_id==Log.id)
            .where(Member.generation_id==admission.generation_id).order_by(Member.ordinal))).all()
    ctx = replace(synthetic_context(),current_messages=tuple(m.content for m,n in rows),
                  current_refs=tuple((m.id,n,True) for m,n in rows))
    turn = await load_turn(sessions,handle,ctx)
    if usable and turn.channel=="h5":
        turn = replace(turn,capability=Capabilities(1,None,None))
    return handle,VoicePlan(turn,())


async def settle(case, admission, now, *, safe=True, account_zone=None, usable=True, **kw):
    handle,snapshot = await prepare(case,admission,usable=usable)
    checked = check(snapshot.turn.inputs,**kw)
    result = await authorize(case[0],handle,snapshot,checked,safe=safe,clock=lambda:now,account_zone=account_zone)
    async with case[0]() as db:
        stored = await db.get(ChatGroupAttempt,handle.generation_id)
        assert stored.delivery["permission"]["route"]==result.permission.route
        assert stored.delivery["listening"]==result.listening
        assert "明天再说呀" not in str(stored.delivery)
    return handle,result


async def state(case, now):
    async with case[0]() as db:
        return await read_listening(db,1,now=now)


@mysql
@pytest.mark.asyncio
@pytest.mark.parametrize("voice_first",[True,False])
async def test_same_group_duration_then_until_and_correction(case,voice_first):
    a = await submit(case,"开会，接下来别发语音",voice=voice_first)
    old,first = await settle(case,a,at(10))
    assert first.permission.route=="text" and (await state(case,at(10))).expires_at==at(10,30)
    b = await submit(case,"两个小时",1,voice=not voice_first)
    _,result = await settle(case,b,at(10,1),time_index=1,time_kind="duration")
    assert result.listening["time"]=="duration" and (await state(case,at(10,2))).expires_at==at(12)
    c = await submit(case,"到下午五点",2,voice=voice_first)
    _,result = await settle(case,c,at(10,2),time_index=2,time_kind="until")
    assert (await state(case,at(10,2))).expires_at==at(17)
    d = await submit(case,"从现在起只需十分钟",2,voice=not voice_first)
    h,last = await settle(case,d,at(10,3),time_index=3,time_kind="duration",time_span=[6,9])
    assert (await state(case,at(10,3))).expires_at==at(10,12)
    assert not (await state(case,at(10,12))).restricted
    assert not await life.fail(old,"llm_failed",sessions=case[0])
    async with case[0]() as db:
        events = list(await db.scalars(select(Event).order_by(Event.id)))
        assert len(events)==4 and len({e.action_id for e in events})==1
        assert events[1].sources["time"]["span"]==[0,4]
        assert events[3].sources["from_now"] and events[3].time_at==at(10,2)
        assert events[3].sources["time"]["span"]==[6,9]
    await success(case,h)


@mysql
@pytest.mark.asyncio
async def test_first_validation_on_retry_never_restarts_and_new_group_is_independent(case):
    a = await submit(case,"两小时别发语音")
    await terminate(case,a,"deadline_exceeded")
    assert not (await state(case,at(10,4))).restricted
    r = await retry(case,"retry-first",await eligibility(case))
    h,verdict = await settle(case,r,at(10,5),time_index=0,time_kind="duration",time_span=[0,3])
    assert verdict.listening["outcome"]=="applied" and (await state(case,at(10,5))).expires_at==at(12)
    assert await life.fail(h,"llm_failed",sessions=case[0])
    assert (await state(case,at(10,6))).expires_at==at(12)
    second = await retry(case,"retry-late",await eligibility(case))
    h,late = await settle(case,second,at(12),time_index=0,time_kind="duration",time_span=[0,3])
    assert late.listening["outcome"]=="unchanged" and not (await state(case,at(12))).restricted
    await life.fail(h,"llm_failed",sessions=case[0])
    new = await submit(case,"今天天气怎么样",when=at(12,4))
    _,plain = await settle(case,new,at(12,5),action="keep",voice_request="auto",reply_mode="voice")
    assert plain.permission.route=="process"
    async with case[0]() as db:
        assert await db.scalar(select(func.count()).select_from(Event))==1


@mysql
@pytest.mark.asyncio
async def test_unauthorized_restore_old_source_and_valid_change(case):
    await submit(case,"刚刚下课",voice=True)
    a = await submit(case,"开会呢，不方便听，打字吧",voice=True)
    h,first = await settle(case,a,at(10),index=1,voice_request="auto",reply_mode="voice")
    assert first.permission.route=="text"
    await success(case,h)
    async with case[0]() as db:
        old_id = (await db.scalar(select(Event))).action_id
    for minute,(words,channel,params) in enumerate([
        ("现在可以听了","open",{}),("她说现在能听了","h5",{}),("说句晚安","h5",{"trigger_message_id":old_id}),
        ("现在可以听了","h5",{"span":[0,90]}),("这条请打字","h5",{"action":"keep"})],1):
        a = await submit(case,words,minute,channel=channel)
        h,d = await settle(case,a,at(10,minute),**{"action":"restore","voice_request":"auto","reply_mode":"voice",**params})
        assert d.permission.route=="text" and d.listening["outcome"]==("none" if minute==5 else "unconfirmed")
        if channel=="open":
            assert d.listening["action"]=="open_key_only"
        await success(case,h)
        assert (await state(case,at(10,minute))).expires_at==at(10,30)
    failed = await submit(case,"我现在能听了",6)
    await terminate(case,failed,"deadline_exceeded")
    assert (await state(case,at(10,6))).expires_at==at(10,30)
    restore = await submit(case,"现在能听了，给我发条语音吧",7)
    h,last = await settle(case,restore,at(10,7),action="restore",span=[0,5],
                          voice_request="prefer_voice",reply_mode="voice")
    assert last.listening["outcome"]=="applied" and last.permission.route=="process"
    await life.fail(h,"llm_failed",sessions=case[0])
    assert not (await state(case,at(10,8))).restricted


@mysql
@pytest.mark.asyncio
async def test_no_permission_no_d3_no_success_no_unrecoverable_retry(case):
    a = await submit(case,"怎么走")
    h,p = await settle(case,a,at(10),action="keep",voice_request="illegal",reply_mode="voice",usable=False)
    assert p.permission.route=="status" and p.permission.retry
    await life.fail(h,"llm_failed",sessions=case[0])
    assert (await eligibility(case))["can_resend"]
    a = await submit(case,"这条请打字。接下来两小时别发语音，明天有什么安排？",1)
    h,p = await settle(case,a,at(10,1),span=[0,200],voice_request=None,reply_mode="voice",usable=False)
    assert p.listening["outcome"]=="unconfirmed" and p.permission.route=="text"
    assert not (await state(case,at(10,1))).restricted
    await success(case,h)
    a = await submit(case,"只发语音且必须给可复制代码",2)
    h,p = await settle(case,a,at(10,2),action="keep",voice_request="voice_only",usable=False)
    assert p.permission.reason=="conflict" and not p.permission.retry
    await life.fail(h,"llm_failed",sessions=case[0])
    assert not (await eligibility(case))["can_resend"]
    with pytest.raises(life.AdmissionError):
        await retry(case,"forbidden",{"group_id":a.generation_id,"group_version":"1"})


@mysql
@pytest.mark.asyncio
async def test_stale_generation_cannot_act_and_bad_duration_defaults_only_once(case):
    a = await submit(case,"现在不方便听")
    old,snap = await prepare(case,a)
    b = await submit(case,"两个小时",1)
    with pytest.raises(life.LostOwnership):
        await authorize(case[0],old,snap,check(snap.turn.inputs),safe=True,clock=lambda:at(10,2))
    _,d = await settle(case,b,at(10,2),time_kind="duration",time_index=1,time_span=[0,20])
    assert d.listening["outcome"]=="default_applied"
    assert (await state(case,at(10,29,59))).expires_at==at(10,30)
    assert not (await state(case,at(10,30))).restricted


@mysql
@pytest.mark.asyncio
@pytest.mark.parametrize("words,received,expected,zone",[
    ("今天下午五点前别发语音",at(10),at(17),None),
    ("东京时间下午五点前别发语音",at(10),at(16),"UTC"),
    ("今天下午五点前别发语音",at(10),at(25),"UTC"),
    ("今天下午五点前别发语音",at(17),None,None),
    ("今天下午五点前别发语音",at(17,30),None,None)])
async def test_absolute_time_account_and_expired(case,words,received,expected,zone):
    a = await submit(case,words,when=received)
    await settle(case,a,received,time_index=0,time_kind="until",time_span=[0,words.index("前")],account_zone=zone)
    assert (await state(case,received)).expires_at==expected
