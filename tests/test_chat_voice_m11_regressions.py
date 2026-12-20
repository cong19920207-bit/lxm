"""回归 STEP-048 发现的限时禁听、指定内容、历史转写和加工时限问题。"""
from dataclasses import replace
from datetime import datetime, timedelta
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from backend.models import ChatGroupAttempt
from backend.services import chat_voice_arrangement as arr, chat_voice_processing as proc, chat_voice_synthesis as synth
from backend.services import chat_voice_records as records, chat_voice_stats as stats
from backend.services.chat_voice_delivery import Delivery
from backend.services.chat_completed_history import HistoryMessage
from backend.services.chat_voice_decision import authorize, verify_action
from backend.services.chat_voice_reply import inspect_reply, verify_requirement
from backend.services.chat_voice_listening import ListeningState
from backend.services.chat_voice_targets import match_targets, reference_hints, target_text
from backend.utils.llm_client import LLMClient
from tests.test_chat_voice_admission import case
from tests.chat_ops_support import example, GID, RID
from tests.test_chat_voice_delivery import cap, credentials, published, check, commit, Provider
from tests.test_chat_voice_decision import mysql, submit, prepare, at, state
from tests.test_chat_voice_reply import plan, response
from tests.test_chat_voice_arrangement import setup, reviewed, packed, voice, text

BAN = "接下来两小时别发语音，我在开会。"
PROMISE = "好哒小禾，你安心开会呀，我接下来两小时都发文字，不打扰你～"
HISTORY = "请用语音原样读我上一轮说的那句。"
BOTH = "用语音说早安和晚安，行程发文字。"
PLAN = "明天上午十点去图书馆。"


def ban_reply(mid):
    return inspect_reply(response(PROMISE, remove=["need_voice_processing","speech_style"],
        voice_request="text_only", reply_mode="text", listening_state_action="disable",
        trigger_message_id=mid, trigger_span=[0,len(BAN)], time_kind="duration",
        time_message_id=mid, time_span=[0,6]))


def test_exact_numeric_reference_keeps_raw_evidence():
    m, = plan(BAN).turn.inputs
    raw = ban_reply(str(m.id))
    trigger,timing,reason,_ = verify_action({m.id:m},raw)
    assert reason=="verified" and trigger.message_id==m.id and timing.duration==timedelta(hours=2)
    assert raw.get("trigger_message_id")==str(m.id) and "trigger_message_id:invalid" in raw.issues
    for bad in (True,201., "0201","２０１","201.0","201 ","+201","-201","202","2e2","1"*100):
        assert not verify_action({m.id:m},ban_reply(bad))[0]
    for invalid in (replace(m,body="转述"+m.body), replace(m,origin=replace(m.origin,origin="unverified"))):
        assert not verify_action({m.id:invalid},raw)[0]


@mysql
@pytest.mark.asyncio
async def test_two_hours_survives_a_new_db_session(case):
    handle,ctx=await prepare(case,await submit(case,BAN))
    checked=ban_reply(str(ctx.turn.inputs[0].id))
    choice=await authorize(case[0],handle,ctx,checked,safe=True,clock=lambda:at(10))
    assert choice.listening["outcome"]=="applied"
    assert (await state(case,at(11,59))).expires_at==at(12)
    assert not (await state(case,at(12))).restricted


@pytest.mark.asyncio
async def test_unconfirmed_cannot_promise_or_report_a_restriction():
    ctx,_,d=setup(PROMISE,context=plan(BAN),path="text",kind="text_only")
    raw=ban_reply("202")
    selection=await reviewed((ctx,raw,replace(d,listening={"outcome":"unconfirmed"})))
    assert not selection.items and selection.reason=="listening_claim"
    confirmed = replace(d,listening={"outcome":"applied"})
    assert (await reviewed((ctx,ban_reply("201"),confirmed))).items
    fallback = replace(d,listening={"outcome":"default_applied"})
    assert not (await reviewed((ctx,raw,fallback))).items
    changed = inspect_reply(response("接下来三个小时我都发文字",remove=["need_voice_processing","speech_style"],
        voice_request="text_only",reply_mode="text",listening_state_action="disable",
        trigger_message_id=201,trigger_span=[0,len(BAN)],time_kind="duration",time_message_id=201,time_span=[0,6]))
    assert not (await reviewed((ctx,changed,confirmed))).items


def request_item(start,end,n=1):
    return dict(message_id="201",kind="requested",span=[start,end],draft_positions=[n])


@pytest.mark.parametrize("body",["分别发两条语音，一条说早安，另一条说晚安。","早安和晚安用声音说，行程用文字。",
    "用同一条语音说「早安」和「晚安」，行程发文字。","用语音说晚安，顺便聊聊明天。"])
def test_missing_evidence_never_counts_an_itinerary_as_a_greeting(body):
    ctx,raw,d=setup(PLAN,context=plan(body),kind="prefer_voice")
    assert d.targets.status=="unverified"
    assert not d.permission.voice
    assert verify_requirement(ctx,raw).voice_request!="text_only"


@pytest.mark.asyncio
async def test_mixed_order_and_unknown_text_items_are_not_spoken():
    ctx=plan(BOTH)
    ts=[request_item(4,6),request_item(7,9,2)]
    original=setup("早安","晚安",PLAN,context=ctx,kind="prefer_voice",voice_targets=ts)
    assert original[-1].targets.status=="verified"
    for incoming in (packed(voice("早安"),voice("晚安"),voice(PLAN),target_map={"t1":[1],"t2":[2]}),
                     packed(voice("早安晚安明天上午十点"),text("去图书馆。"),target_map={"t1":[1],"t2":[1]}),
                     packed(voice("早安晚安"+PLAN),target_map={"t1":[1],"t2":[1]})):
        guarded=await reviewed(original,incoming)
        assert guarded.source=="original"
        assert [b.type for b in guarded.items]==["voice","voice","text"]
    ok=await reviewed(original,packed(voice("早安晚安"),text(PLAN),target_map={"t1":[1],"t2":[1]}))
    assert ok.source=="processed" and len(ok.target_map)==2
    direct=setup("早安","晚安",PLAN,path="direct",context=ctx,kind="prefer_voice",voice_targets=ts)
    assert [b.type for b in (await reviewed(direct)).items]==["voice","voice","text"]


def test_cannot_substitute_the_written_topic_for_the_voice_targets():
    pos=BOTH.index("行程")
    ctx,raw,d=setup("我记好行程了。",context=plan(BOTH),kind="prefer_voice",
                    voice_targets=[request_item(pos,pos+2)])
    assert not d.permission.voice and d.targets.status=="unverified"
    assert not any(t.matched for t in d.targets.items)
    assert d.request.voice_request=="prefer_voice" and d.request.requires_text


@pytest.mark.parametrize("commands",[
    ("用语音恭喜我，再把明天上午十点前确认入职的提醒和链接用文字发我。",),
    ("用语音恭喜我。","明天上午十点前确认入职的提醒和链接用文字发我。")])
def test_written_clause_cannot_become_a_target_when_congratulation_is_free_form(commands):
    deadline = "明天上午十点前确认入职"
    start = commands[-1].index(deadline)
    item = dict(request_item(start,start+len(deadline),2),message_id=200+len(commands))
    _,_,d = setup("恭喜你呀！",deadline,"https://example.com/confirm",context=plan(*commands),
                  kind="prefer_voice",voice_targets=[item])
    assert d.targets.status=="unverified" and not d.permission.voice
    assert not any(t.matched for t in d.targets.items)


@mysql
@pytest.mark.asyncio
async def test_only_requested_lines_are_synthesized_and_committed(case,cap,monkeypatch):
    handle,ctx = await prepare(case,await submit(case,BOTH))
    ctx = replace(ctx,turn=replace(ctx.turn,capability=cap,terminal="desktop_chrome"))
    async with case[0].begin() as db:
        row = await db.get(ChatGroupAttempt,handle.generation_id)
        row.playback = {"terminal":"desktop_chrome","can_play":True}
    monkeypatch.setattr(synth,"current_capability",AsyncMock(return_value=cap))
    mid = str(ctx.turn.inputs[0].id)
    ts = [dict(request_item(4,6),message_id=mid),dict(request_item(7,9,2),message_id=mid)]
    raw = inspect_reply(response("早安","晚安",PLAN,voice_request="prefer_voice",
                                 need_voice_processing=False,voice_targets=ts))
    d = await authorize(case[0],handle,ctx,raw,safe=True)
    selected = await arr.prepare_delivery(case[0],handle,ctx,raw,d,{},AsyncMock(return_value=(True,"")))
    a = synth.Attempt(case[0],handle,ctx,d,selected)
    provider = Provider(1200,1200)
    clips = await synth.synthesize(a,client=provider,storage=case[1])
    assert sorted(call[2] for call in provider.calls)==["早安","晚安"]
    assert await commit(Delivery(a,raw,clips,True))=="success"
    result = (await check(case,a,["voice","voice","text"]))["final"]
    assert result["voice_satisfied"] and result["complete_targets"]==2
    assert [t["message_ids"] for t in result["targets"]]==[[m["message_id"]] for m in result["items"][:2]]


@pytest.mark.parametrize("kind",["voice_only","prefer_voice"])
def test_incomplete_evidence_never_improves_actual_match_rate(kind):
    data = example()
    data["targets"] = dict(status="unverified",items=[])
    data["final"] = dict(items=data["final"]["items"][:1],targets=[])
    a = ChatGroupAttempt(user_id=1,group_id=GID,generation_id=GID,channel="h5",operation="send",
                         requirement={"voice_request":kind},delivery=data)
    g = SimpleNamespace(state="success",phase="terminal",reason=None,accepted_at=None,terminal_at=None,round_id=RID)
    row = stats.enrich(records.classify(a,g),a)
    assert row["match"]=="unverified" and row["voice_count"]==1
    rates,_,_ = stats.settle([row],[row],{})
    assert rates["first"]==rates["attempt"]==rates["final"]==dict(n=0,d=1)
    del data["final"]
    g.state,g.reason,g.round_id = "failed","llm_failed",None
    assert records.classify(a,g)["match"]=="none"


def test_independent_exact_positions_do_not_invent_missing_or_ambiguous_evidence():
    cmd=plan("分别发两条语音，一条说早安，另一条说晚安。")
    checked=inspect_reply(response("早安呀","晚安啦"))
    targets=match_targets(cmd,checked)
    assert targets.status=="verified" and [t.draft_positions for t in targets.items]==[(1,),(2,)]
    assert [target_text(cmd,t) for t in targets.items]==["早安","晚安"]
    assert match_targets(cmd,inspect_reply(response("早安呀","你好吗"))).status=="unverified"
    assert match_targets(cmd,inspect_reply(response("早安早安","晚安"))).status=="unverified"
    assert match_targets(plan("只是想听你说话"),checked).status=="none"
    assert match_targets(plan("请用语音说声晚安吧"),inspect_reply(response("晚安呀"))).status=="verified"
    assert match_targets(cmd,inspect_reply(response("早安","晚安",voice_targets=[]))).status=="unverified"


def test_one_exact_quote_can_span_all_drafts_but_must_be_complete():
    a,b = "今天先把窗帘拉好，慢慢放下肩膀。","明天醒来，记得给阳台那盆花浇水。"
    ctx = plan("请用语音分两条读完「"+a+b+"」")
    result = match_targets(ctx,inspect_reply(response(a,b)))
    assert result.status=="verified" and len(result.items)==1
    assert result.items[0].draft_positions==(1,2) and target_text(ctx,result.items[0])==a+b
    for parts in ((b,a),(a,b,"无关内容"),(a,),(a,b.replace("明天","今天"))):
        assert match_targets(ctx,inspect_reply(response(*parts))).status!="verified"


@pytest.mark.parametrize("role,body,command",[
    ("user","我周三不去。",HISTORY), ("user","两小时别发语音",HISTORY),
    ("assistant","祝你好梦。","请把你上一轮说的那句用语音原样读一遍。")])
def test_unique_completed_turn_reference(role,body,command):
    past=(HistoryMessage(91,"user",body if role=="user" else "晚安",None,1,"voice"),
          HistoryMessage(92,"assistant",body if role=="assistant" else "知道啦。",None,2,"voice"))
    ctx=plan(command,history=past)
    mid=91 if role=="user" else 92
    target=dict(message_id="201",span=[0,len(command)],kind="verbatim",draft_positions=[1],
                source_message_id=str(mid),source_role=role,source_span=[0,len(body)])
    for kwargs in (dict(voice_targets=[target]), {}):
        t=match_targets(ctx,inspect_reply(response(body,**kwargs)))
        assert t.status=="verified" and target_text(ctx,t.items[0])==body
        assert t.items[0].source_message_id==mid
    for bad in (dict(source_status="unresolved"),dict(source_message_id="99"),dict(source_span=[0,2])):
        assert match_targets(ctx,inspect_reply(response(body,voice_targets=[dict(target,**bad)]))).status=="unresolved"
    assert match_targets(replace(ctx,budget_closed=True),inspect_reply(response(body))).status=="unresolved"


def test_no_guessing_ambiguous_or_inaccessible_history():
    a=HistoryMessage(91,"user","我不去。",None,1,"voice")
    b=HistoryMessage(92,"user","我去。",None,2,"text")
    c=HistoryMessage(93,"assistant","好。",None,3)
    checked=inspect_reply(response(a.content))
    for ctx in (plan(HISTORY,history=(a,b,c)), plan(HISTORY), plan(HISTORY,history=(a,c),channel="open"),
                plan("请用语音原样读另一个账号上一轮说的那句。",history=(a,c))):
        assert match_targets(ctx,checked).status=="unresolved"
    assert match_targets(plan(HISTORY,history=(a,c)),inspect_reply(response(b.content))).status=="verbatim_mismatch"


@mysql
@pytest.mark.asyncio
@pytest.mark.parametrize("words,voice_source",[
    ("我周三不去。",False),("我周三不去。",True),("两小时别发语音",False),("接下来两小时我只发文字。",True)])
async def test_verified_previous_turn_reaches_one_voice_message_without_changing_listening(
        case,cap,monkeypatch,words,voice_source):
    from tests.test_chat_voice_history import fixture,read
    from backend.models import ChatVoiceListening
    from sqlalchemy import select
    handle,ctx,src = await fixture(case,body=words,command=HISTORY,voice=voice_source)
    ctx = replace(ctx,turn=replace(ctx.turn,capability=cap,terminal="desktop_chrome"))
    assert src.message_type==("voice" if voice_source else "text")
    monkeypatch.setattr(synth,"current_capability",AsyncMock(return_value=cap))
    checked = read(ctx,src)
    d = await authorize(case[0],handle,ctx,checked,safe=True)
    assert d.targets.items[0].source_message_id==src.id and d.listening["outcome"]=="none"
    selected = await arr.prepare_delivery(case[0],handle,ctx,checked,d,{},AsyncMock(return_value=(True,"")))
    attempt = synth.Attempt(case[0],handle,ctx,d,selected)
    provider = Provider(1400)
    clips = await synth.synthesize(attempt,client=provider,storage=case[1])
    assert [call[2] for call in provider.calls]==[words]
    assert await commit(Delivery(attempt,checked,clips,True))=="success"
    final = (await check(case,attempt,["voice"],history=1))["final"]
    assert final["voice_satisfied"] and final["complete_targets"]==1
    async with case[0]() as db:
        assert await db.scalar(select(ChatVoiceListening)) is None


@mysql
@pytest.mark.asyncio
async def test_past_disable_words_are_read_only_even_with_a_false_model_action(case):
    from tests.test_chat_voice_history import fixture
    line = "两小时别发语音"
    handle,ctx,src = await fixture(case,body=line,command=HISTORY,voice=True)
    false = inspect_reply(response("现在还在这个时间里呢，我没法发语音呀",voice_request="conflict",
        reply_mode="text",listening_state_action="disable",trigger_message_id=src.id,
        trigger_span=[0,len(line)],time_kind="duration",time_message_id=src.id,time_span=[0,3]))
    decision = await authorize(case[0],handle,ctx,false,safe=True)
    assert decision.listening["outcome"]=="unconfirmed" and not decision.permission.voice
    assert not (await state(case,at(11))).restricted
    assert not (await reviewed((ctx,false,decision))).items


def test_history_hints_distinguish_active_state_from_quoted_words():
    past = (HistoryMessage(91,"user","两小时别发语音",None,1,"voice"),
            HistoryMessage(92,"assistant","收到了",None,2))
    for restricted in (False,True):
        turn = replace(plan(HISTORY).turn,listening=ListeningState(restricted,None,None))
        assert not reference_hints(turn)
        hint = reference_hints(turn,past)
        assert ("当前禁听仍生效" if restricted else "当前无有效禁听") in hint
        assert "两小时" not in hint and '"source_message_id":91' in hint
    assert not reference_hints(plan(HISTORY,channel="open").turn,past)


@pytest.mark.parametrize("body,count",[
    ("用同一条语音说「早安」和「晚安」，行程发文字。",1),
    ("请用两条语音分别说「早安」和「晚安」，行程发文字。",2),
    ("请用语音说「恭喜你，面试过啦！」，再把入职提醒和链接用文字发我。",1)])
def test_mixed_target_coordinates_cannot_replace_missing_message_bodies(body,count):
    ctx = plan(body)
    hint = reference_hints(ctx.turn)
    assert "messages" in hint and "content" in hint and f"{count} 条声音原稿" in hint
    assert "早安" not in hint and "恭喜你" not in hint
    assert not reference_hints(plan(body,channel="open").turn)
    missing = json.loads(hint[hint.index("[{"):])
    for i,item in enumerate(missing):
        item["draft_positions"] = [min(i+1,count)]
    _,_,decision = setup(PLAN,context=ctx,kind="prefer_voice",voice_targets=missing)
    assert decision.targets.status=="unverified" and not decision.permission.voice
    assert len(decision.targets.items)==len(missing)
    assert not any(target.matched for target in decision.targets.items)


@pytest.mark.asyncio
async def test_optional_offsets_cannot_displace_source_ids_or_the_previous_turn():
    from tests.test_chat_voice_context import sample, Counter, freeze
    counter = Counter()
    async with counter._client:
        for task in ("用语音说"+"、".join(f"第{i}项" for i in range(20)),HISTORY):
            raw = sample((task,),max_total=1024,memory=0,character_knowledge=0)
            if task==HISTORY:
                raw = replace(raw,modules={**raw.modules,"system":"甲"*450})
            turn = replace(raw.voice,inputs=plan(task).turn.inputs,group_id="g")
            baseline = replace(turn,inputs=(replace(turn.inputs[0],origin=None),))
            without = await freeze(replace(raw,voice=baseline),counter)
            assert without.history.message_ids and not without.voice_plan.budget_closed
            frozen = await freeze(replace(raw,voice=turn),counter)
            assert not frozen.voice_plan.budget_closed and "201（" in frozen.modules["chat_voice"]
            assert frozen.history.message_ids==without.history.message_ids
            assert "voice_targets" not in frozen.modules["chat_voice"]


def test_negative_command_and_written_quotes_cannot_be_designated_as_voice():
    for body in ("不要用语音读「早安」。","别读「早安」，用文字发。","不要再念我上一轮说的那句。"):
        ctx = plan(body)
        assert not reference_hints(ctx.turn)
        assert match_targets(ctx,inspect_reply(response("早安"))).status!="verified"
    ctx = plan("用语音说「早安」，「晚安」用文字发。")
    targets = match_targets(ctx,inspect_reply(response("早安","晚安")))
    assert targets.status=="verified" and [target_text(ctx,t) for t in targets.items]==["早安"]
    assert match_targets(plan("用语音读「不要发语音」。"),inspect_reply(response("不要发语音"))).status=="verified"


@pytest.mark.asyncio
async def test_missing_one_target_retains_two_denominators_and_never_reads_the_other_topic():
    bundle = setup("早安",PLAN,context=plan(BOTH),kind="prefer_voice",path="direct",
                   voice_targets=[request_item(4,6)])
    targets = bundle[-1].targets
    assert targets.status=="unverified"
    assert [(target_text(bundle[0],t), t.matched) for t in targets.items]==[("早安",True),("晚安",False)]
    selected = await reviewed(bundle)
    assert [(m.type,m.content) for m in selected.items]==[("voice","早安"),("text",PLAN)]
    assert dict(selected.target_map)=={"t1":(1,)}


@pytest.mark.asyncio
async def test_combined_mixed_draft_requires_a_provable_separation():
    command = "用同一条语音说「早安」和「晚安」，行程发文字。"
    bundle = setup("早安，晚安，"+PLAN,context=plan(command),kind="prefer_voice")
    links = {"t1":[1],"t2":[1]}
    split = await reviewed(bundle,packed(voice("早安，晚安"),text(PLAN),target_map=links))
    assert split.source=="processed"
    leak = await reviewed(bundle,packed(voice("早安，晚安，明天上午十点"),text("去图书馆。"),target_map=links))
    assert leak.source=="original" and [m.type for m in leak.items]==["text"]


@pytest.mark.asyncio
async def test_voice_polish_request_is_bounded_and_does_not_enable_reasoning():
    sent=[]
    def handler(req):
        sent.append(json.loads(req.content))
        assert req.extensions["timeout"]["read"]<=30
        return httpx.Response(200,json={"choices":[{"message":{"content":"ok"}}]})
    _,checked,choice=setup("你好")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client=LLMClient()
        client._client=http
        result=await proc.dispatch(checked,choice.permission,datetime.utcnow()+timedelta(seconds=70),
                                   AsyncMock(return_value="测试稿"),client=client)
    assert result.calls==len(sent)==1 and sent[0]["thinking"]=={"type":"disabled"}


@pytest.mark.asyncio
@pytest.mark.parametrize("path",["direct","voice"])
async def test_mixed_draft_positions_do_not_authorize_other_words_in_a_position(path):
    original = setup("早安，晚安，明天上午十点","去图书馆。",context=plan(BOTH),
                     kind="prefer_voice",path=path)
    links = {"t1":[1],"t2":[1]}
    leaked = packed(voice("早安，晚安，明天上午十点"),text("去图书馆。"),target_map=links)
    selected = await reviewed(original,leaked if path=="voice" else None)
    assert [(m.type,m.content) for m in selected.items]==[("text","早安，晚安，明天上午十点"),("text","去图书馆。")]
    tampered = replace(selected,items=(arr.Item("voice",selected.items[0].content),selected.items[1]))
    with pytest.raises(arr.Rejected):
        arr.final_script(original[0],original[-1],tampered,1)
    if path=="voice":
        corrected = await reviewed(original,packed(voice("早安，晚安"),text(PLAN),target_map=links))
        assert corrected.source=="processed" and arr.final_script(original[0],original[-1],corrected,1)=="早安，晚安"


@pytest.mark.asyncio
async def test_mixed_instructions_in_two_messages_and_later_correction():
    ctx = plan("用语音说早安和晚安。","明天上午十点去图书馆的行程用文字发我。")
    ts = [request_item(4,6),request_item(7,9,2)]
    bundle = setup("早安呀！","晚安啦。",PLAN,context=ctx,kind="prefer_voice",path="direct",voice_targets=ts)
    selected = await reviewed(bundle)
    assert [(m.type,m.content) for m in selected.items]==[("voice","早安呀！"),("voice","晚安啦。"),("text",PLAN)]
    assert bundle[-1].request.requires_text
    changed = setup("早安","晚安",PLAN,context=plan(BOTH,"算了，还是打字吧。"),
                    kind="prefer_voice",path="direct",voice_targets=ts)
    assert all(m.type=="text" for m in (await reviewed(changed)).items)


@pytest.mark.asyncio
async def test_congratulation_and_copyable_info_do_not_need_a_fabricated_literal_target():
    from tests.test_chat_voice_arrangement import LINK
    command = "请用声音恭喜我，再把明天上午十点前确认入职的提醒和链接用文字发我。"
    hello,reminder = "恭喜你，面试过啦！","明天上午十点前确认入职。"
    original = setup(hello,reminder,LINK,context=plan(command),kind="prefer_voice")
    assert original[-1].targets.status=="none"
    ok = await reviewed(original,packed(voice(hello),text(reminder),text(LINK)))
    assert ok.source=="processed" and not ok.target_map
    assert arr.final_script(original[0],original[-1],ok,1)==hello
    for wrong in (packed(text(hello),voice(reminder),text(LINK)),
                  packed(voice(hello+reminder),text(LINK)),packed(voice(hello),text(reminder))):
        result = await reviewed(original,wrong)
        assert result.source=="original" and all(m.type=="text" for m in result.items)


@pytest.mark.asyncio
@pytest.mark.parametrize("voice_line,allowed",[
    ("早安呀～晚安呀～",True),("早安呀，晚安啦！",True),
    ("早安呀～明天十点晚安呀～",False),("早安呀～晚安，明天见",False)])
async def test_merged_greeting_can_keep_particles_without_reading_the_itinerary(voice_line,allowed):
    cmd="用同一条语音说「早安」和「晚安」，行程发文字。"
    bundle=setup(voice_line,PLAN,context=plan(cmd),kind="prefer_voice",path="direct")
    selected=await reviewed(bundle)
    assert [m.type for m in selected.items]==["voice" if allowed else "text","text"]
    if allowed:
        assert arr.final_script(bundle[0],bundle[-1],selected,1)==voice_line
        assert dict(selected.target_map)=={"t1":(1,),"t2":(1,)}


@pytest.mark.asyncio
async def test_greeting_pause_can_change_but_a_range_or_negation_cannot():
    ctx = plan("用同一条语音说「早安」和「晚安」，行程发文字。")
    original = setup("早安呀～晚安呀～",PLAN,context=ctx,kind="prefer_voice")
    proposed = packed(voice("早安呀。晚安呀。"),text(PLAN),target_map={"t1":[1],"t2":[1]})
    result = await reviewed(original,proposed)
    assert result.source=="processed" and arr.final_script(ctx,original[-1],result,1)=="早安呀。晚安呀。"
    for before,after in [("三～五人","三。五人"),("不～去","不去"),("早安～别去","早安去")]:
        assert not arr.preserved([arr.Item("text",before)],[arr.Item("voice",after)])


@pytest.mark.asyncio
async def test_preserve_explicit_grouping_when_processing_an_eligible_original():
    for command,original,proposed,links in [
        ("用同一条语音说「早安」和「晚安」，行程发文字。",("早安，晚安",PLAN),
         (voice("早安"),voice("晚安"),text(PLAN)),{"t1":[1],"t2":[2]}),
        ("请用两条语音分别说「早安」和「晚安」，行程发文字。",("早安","晚安",PLAN),
         (voice("早安，晚安"),text(PLAN)),{"t1":[1],"t2":[1]})]:
        bundle = setup(*original,context=plan(command),kind="prefer_voice")
        selected = await reviewed(bundle,packed(*proposed,target_map=links))
        assert selected.source=="original"
        assert [m.content for m in selected.items if m.type=="voice"]==list(original[:-1])
        assert selected.items[-1].type=="text"


def test_earlier_quotation_cannot_switch_the_speaker_or_use_a_repeated_occurrence():
    words = "我周三不去。"
    command = "请把我之前说的「"+words+"」原样读一遍。"
    past = (HistoryMessage(91,"user","知道了",None,1),HistoryMessage(92,"assistant",words,None,2))
    target = dict(message_id=201,span=[0,len(command)],kind="verbatim",draft_positions=[1],
                  source_message_id=92,source_role="assistant",source_span=[0,len(words)])
    checked = inspect_reply(response(words,voice_targets=[target]))
    assert match_targets(plan(command,history=past),checked).status=="unresolved"
    mine = replace(past[0],content=words)
    valid = inspect_reply(response(words,voice_targets=[dict(target,source_message_id=91,source_role="user")]))
    assert match_targets(plan(command,history=(mine,past[1])),valid).status=="verified"
    repeated = replace(mine,id=90,content=words*2)
    assert match_targets(plan(command,history=(repeated,mine,past[1])),valid).status=="unresolved"


@pytest.mark.asyncio
async def test_quoted_listening_claim_is_read_only_and_cannot_cover_an_extra_claim():
    words = "接下来两小时我只发文字。"
    past = (HistoryMessage(91,"user",words,None,1,"voice"),HistoryMessage(92,"assistant","好的。",None,2))
    ctx = plan(HISTORY,history=past)
    original = setup(words,context=ctx,kind="prefer_voice",path="direct")
    selected = await reviewed(original)
    assert selected.items and arr.final_script(ctx,original[-1],selected,1)==words
    assert original[-1].listening["outcome"]=="none"
    target = dict(message_id=201,span=[0,len(HISTORY)],kind="verbatim",draft_positions=[1],
                  source_message_id=91,source_role="user",source_span=[0,len(words)])
    extra = setup(words,"已恢复语音",context=ctx,kind="prefer_voice",path="direct",voice_targets=[target])
    assert not (await reviewed(extra)).items
