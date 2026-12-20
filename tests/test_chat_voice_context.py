"""普通聊天 Step3，使用固定的分词 HTTP 替身。"""
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4
import os

import pytest
from sqlalchemy import select

from backend.models import ConversationLog as Log, VoiceDraft
from backend.models.chat_lifecycle import ChatGenerationMessage as Member
from backend.routers import chat
from backend.services import chat_voice_context as context, chat_lifecycle_runtime as runtime
from backend.services.chat_completed_history import read_completed_history
from backend.services.chat_voice_capabilities import Capabilities
from backend.services.chat_voice_listening import ListeningState
from backend.services.memory_prompt_builder import PromptBudgetExceeded, compose
from backend.services.memory_token_budget import OfficialTextCounter
from backend.services.prompt_builder import PromptBuilder
from backend.services.step5_reply_config import MODELS, ReplyConfig
from tests.chat_voice_support import resource
from tests.chat_voice_prompt_support import synthetic_context, freeze
from tests.chat_voice_prompt_support import Counter
from tests.test_chat_voice_admission import case, recording, running, success, terminate

pytestmark = pytest.mark.asyncio
mysql = pytest.mark.skipif(os.getenv("CHAT_VOICE_MYSQL") != "1", reason="isolated MySQL opt in")


def sample(messages=("不要发语音", "还是打字吧"), **limits):
    inputs = tuple(context.TurnInput(100+i, text, "voice" if not i else "text", None,
                                     ("0–100ms 悲伤",) if not i else ()) for i, text in enumerate(messages))
    voice = context.TurnVoice("test", "send", "h5", "desktop_chrome", inputs, None,
                              context.VoiceUsage((), None), ListeningState(False,None,None),
                              Capabilities(2,"recording_closed",None))
    return replace(synthetic_context(**limits), current_messages=messages, voice=voice)


@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("search", [True, False])
async def test_actual_render_and_module_charge(model, search):
    raw = sample()
    settings = ReplyConfig("测试",model,search,9,"medium" if search else "default",search)
    conf = raw.config.for_reply(settings)
    raw = replace(raw,config=conf,modules={**raw.modules, "relationship":"当前关系等级：亲密"})
    transport = Counter()._client
    async with transport:
        counter = OfficialTextCounter("https://ark.cn-beijing.volces.com/api/v3",model,"mock",client=transport)
        frozen = await freeze(raw,counter)
        result = await PromptBuilder(None).build_memory_prompt(config=conf,retrieval={},counter=counter,
            user_id=1,user_input=None,recent_conversations=(),relationship_info=None,emotion_context=None,
            round_context={},prepared_context=frozen)
        assert result.prompt == compose(frozen.modules) and not result.over_budget
        assert result.module_charges["chat_voice"] == len(frozen.modules["chat_voice"])
        assert result.prompt.count("当前关系等级") == 1 and "尚未发送过" in result.prompt
        assert "【本轮约束】" not in result.prompt and "收听正常" not in result.prompt
        assert result.prompt.endswith("不要发语音\n还是打字吧")
        assert "悲伤" in result.prompt and "悲伤" not in str(frozen.visible_background)
        assert frozen.current_input == "不要发语音\n还是打字吧"
        assert "悲伤" not in str(frozen.voice_plan.audit()) and "语音" not in str(frozen.voice_plan.audit())
        assert tuple(m.id for m in frozen.voice_plan.history) == frozen.history.message_ids
        assert "只可引用）：1、2、3、4、5、6" in result.prompt
        assert "只可引用" not in frozen.history.rendered_text
        assert frozen.raw.config.reply_settings == settings


async def test_prioritize_immutable_words_and_constraints_at_budget_boundary():
    counter = Counter()
    raw = sample(("不要发语音", "不许读出来"+"甲"*772,"改口了，还是打字吧"),max_total=1024)
    raw = replace(raw,voice=replace(raw.voice, listening=ListeningState(True,None,4),
                                  capability=Capabilities(1,None,"reply_closed")))
    rendered = await freeze(raw,counter)
    assert "本轮约束" in rendered.modules["chat_voice"] and "不便收听" in rendered.modules["chat_voice"]
    assert "未开放" in rendered.modules["chat_voice"] and not rendered.reply_input_truncated
    assert rendered.current_input == "\n".join(raw.current_messages)
    assert "cues" in rendered.voice_plan.dropped and "悲伤" not in compose(rendered.modules)
    tiny = sample(("别发语音"+"甲"*900,"改打字"),max_total=1024)
    full = await freeze(tiny,counter)
    assert full.voice_plan.budget_closed and full.current_input.startswith("别发语音")
    assert full.current_input.endswith("改打字")
    assert full.voice_plan.audit()["ranges"] == [["100",0,904],["101",0,3]]
    for words in (("别发语音", "甲"*500), ("别发语音"+"甲"*500,), ("甲"*500,"改打字")):
        with pytest.raises(PromptBudgetExceeded) as issue:
            await freeze(sample(words,user_input=500),counter)
        assert issue.value.measurement["module"]=="user_input"
    with pytest.raises(PromptBudgetExceeded):
        await freeze(sample(("别发语音"+"甲"*1000,),max_total=1024),counter)
    await counter._client.aclose()


async def test_cue_ranges_and_units():
    cue = dict(start_ms=0,end_ms=200,emotion="sad",speech_rate=3.4,volume=0)
    second = dict(start_ms=220,end_ms=560,emotion="happy")
    assert context.render_cues([cue,second],600)==("0–200ms 悲伤、语速 3.4、音量 0","220–560ms 开心")
    for values in ([cue,second],[cue,cue],[{}],[dict(second,emotion="unknown")],[None]):
        assert not context.render_cues(values,500)
    assert not context.render_cues([dict(second,emotion="neutral")],600)


@pytest.mark.parametrize("words,first,last,keep", [
    ("好啊！可是计划取消了，我真的好难过。", "happy", "happy", False),
    ("我一点也不开心。", "happy", "happy", False),
    ("我现在很开心呀！", "sad", "sad", False),
    ("我没有生气。", "angry", "angry", False),
    ("我不难过。", "sad", "sad", False),
    ("我不难过。", "happy", "happy", True),
    ("开始很高兴，后来我真的好难过。", "happy", "sad", True),
    ("刚才我很难过，现在我很开心。", "sad", "happy", True),
    ("她说「我真的好难过。」", "happy", "happy", True),
    ("念一遍「我很开心」。", "sad", "sad", True),
    ("你觉得我很开心吗？", "sad", "sad", True),
    ("收到好消息，但不要发语音。", "sad", "sad", True),
    ("挺好的。", "happy", "sad", True),
])
async def test_explicit_speech_conflict_drops_clues_without_assigning_an_emotion(words,first,last,keep):
    cues = [dict(start_ms=0,end_ms=200,emotion=first,speech_rate=4),
            dict(start_ms=210,end_ms=510,emotion=last,volume=60)]
    original = context.render_cues(cues,600)
    result = context.render_cues(cues,600,transcript=words)
    assert len(original)==2 and result==(original if keep else ())
    assert [c["emotion"] for c in cues]==[first,last]


@mysql
@pytest.mark.parametrize("text_first", [False, True])
async def test_authorized_mixed_members_and_cleanup(case,monkeypatch,text_first):
    sessions, _, client = case
    async def controlled_stream(*args):
        yield "data: {}\n\n"
    monkeypatch.setattr(chat,"_sse_chat_wait_bundle",controlled_stream)
    draft = await recording(case, "voice", cues=[dict(start_ms=0,end_ms=500,emotion="sad")])
    sends = [{"client_message_id":"voice","voice_draft_id":draft.draft_id},
             {"client_message_id":"link","content":"要链接"}]
    if text_first:
        sends.reverse()
    assert (await client.post("/api/chat/send",json={**sends[0],"voice_client":{
        "terminal":"desktop_chrome","can_play":"yes"}})).status_code==422
    for item in sends:
        response = await client.post("/api/chat/send",json={**item,"voice_client":{
            "terminal":"desktop_chrome","can_play":True}})
        assert response.headers["content-type"].startswith("text/event-stream")
    admission = SimpleNamespace(generation_id=runtime.dispatch.call_args.args[1])
    handle = await running(case,admission)
    async with sessions() as db:
        rows = (await db.execute(select(Log,Member.ordinal).join(Member,Member.conversation_id==Log.id)
            .where(Member.generation_id == handle.generation_id).order_by(Member.ordinal))).all()
    raw = replace(synthetic_context(),current_refs=tuple((r.id,n,True) for r,n in rows),
                  current_messages=tuple(r.content for r,n in rows))
    turn = await context.load_turn(sessions,handle,raw)
    assert turn.terminal=="desktop_chrome" and not turn.capability.can_reply
    assert [m.body for m in turn.inputs]==(["要链接","面试过了"] if text_first else ["面试过了","要链接"])
    assert [m.body for m in turn.inputs if m.cues]==["面试过了"]
    assert "悲伤" in turn.cue_block()
    if text_first:
        await terminate(case,admission)
    else:
        await success(case,handle)
    async with sessions() as db:
        assert (await db.get(VoiceDraft,draft.draft_id)).cues is None
        assert "悲伤" not in str((await db.scalars(select(Log.content))).all())


@mysql
async def test_delivered_round_window_and_distance(case):
    sessions = case[0]
    async with sessions.begin() as db:
        async def add(i, role, key, kind="text", state=None, owner=1):
            row = Log(user_id=owner,role=role,round_id=key,sort_seq=i,message_type=kind,content="合成",delivery_status=state)
            db.add(row)
            await db.flush()
            if kind=="voice":
                db.add(resource(row))
            return row.id
        async def read():
            await db.flush()
            return await context.usage(db,1,await read_completed_history(db,1))
        delivered = {}
        for i in range(41):
            k = str(uuid4())
            await add(10*i+1,"user",k,state="delivered")
            await add(10*i+2,"assistant",k)
            if i in (0,6):
                delivered[i] = tuple([await add(10*i+j,"assistant",k,"voice") for j in range(3,6 if not i else 4)])
            if i==6:
                await add(68,"user",None,state="failed_error")
                await add(69,"assistant",str(uuid4()),"voice")
            if i in (0,2,3,6,9,40):
                summary = await read()
                assert summary.distance == (i+1 if i<6 else i-5)
                assert summary.last[1]==delivered[0 if i<6 else 6]
                if i==9:
                    assert "最近 10 轮语音回复次数：2 次" in summary.render()
                    assert len(summary.rounds[-1][1])==3
                if i==40:
                    assert "最近 10 轮语音回复次数：0 次" in summary.render()
        partial = await add(420,"user","broken",state="delivered")
        db.add(Log(user_id=1,role="assistant",round_id="broken",sort_seq=421,message_type="voice",content="缺记录"))
        assert partial and "未知" in (await read()).render()
