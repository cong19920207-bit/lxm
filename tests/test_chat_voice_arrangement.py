"""普通聊天实现级返回检查。场景依 PRD §5.4，使用固定模型桩，不含真人信息。"""
from dataclasses import replace
from datetime import datetime, timedelta
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from backend.models import ChatGroupAttempt
from backend.services import chat_voice_arrangement as arrange, chat_voice_processing as proc
from backend.services.chat_voice_decision import Decision, authorize
from backend.services.chat_voice_reply import inspect_reply, verify_requirement
from backend.services.chat_voice_targets import match_targets
from backend.services.chat_completed_history import HistoryMessage
from tests.test_chat_voice_reply import plan, response, verdict
from tests.test_chat_voice_decision import submit, prepare, mysql
from tests.test_chat_voice_admission import case
from tests.test_chat_voice_processing import controls

pytestmark = pytest.mark.asyncio
LINK = "https://example.com/confirm"
ORIGINAL = "如果你有空，我周三下午三点陪你练习。"
SOURCES = ("得知你通过了面试，我非常高兴。","记得明天上午十点前确认入职。",LINK)


def text(body):
    return dict(type="text",content=body)


def voice(body,style="gentle"):
    return dict(type="voice",content=body,speech_style=style)


def packed(*messages, **kw):
    return json.dumps(dict(messages=list(messages),**kw),ensure_ascii=False)


def setup(*original, context=None, kind="auto", path="voice", **kw):
    context = context or plan("你好")
    reply = inspect_reply(response(*original,voice_request=kind,reply_mode="text" if path=="text" else "voice",
                                   need_voice_processing=path!="direct",**kw))
    proof = verify_requirement(context,reply)
    targets = match_targets(context,reply)
    choice = verdict(reply,proof,targets=targets)
    return context, reply, Decision(proof,targets,choice,{"outcome":"none"})


async def reviewed(bundle, raw=None, *, reason="returned", safety=None):
    path = {"text":"text","process":"voice"}.get(bundle[-1].permission.route,"skip")
    return await arrange.review(*bundle,proc.Processing(path,reason,int(bool(raw)),raw),
                                safety or AsyncMock(return_value=(True,"")))


@pytest.mark.parametrize("raw",[
    '前缀[{"type":"text","content":"晚安"}]', '{"messages":[{"type":"text","content":"晚安"}]}',
    '[[{"type":"text","content":"晚安"}]]','[{"type":"text","content":"错","content":"晚安"}]',
    '[{"type":"text","content":"晚安","tool":null}]','[{"type":"text","content":"晚安","speech_style":"happy"}]',
    '[{"type":"text","content":"晚安"},{"type":"text","content":" "}]','[{"type":"text","content":12}]',
    '[{"type":"text","content":"晚安"},{"type":"voice","content":"呀"}]', '[]', 'null',
    '[{"type":"text","content":"晚安","type":"text"}]',json.dumps([text("晚安")]*6)])
async def test_invalid_text_never_extract_inner_array(raw):
    selection = await reviewed(setup("晚安",path="text"),raw)
    assert selection.reason=="structure" and selection.items==(arrange.Item("text","晚安"),)


async def test_text_array_keeps_all_positions_and_old_template(controls):
    bundle = setup("晚安。明天见。",path="text")
    choice = await reviewed(bundle,json.dumps([text("晚安。"),text("明天见。")]))
    assert choice.source=="processed" and [item.content for item in choice.items]==["晚安。","明天见。"]
    inputs = dict(step5_inner_monologue="",step5_emotion_label="开心",step5_emotion_confidence=.7,
                  step5_relation_change_delta=0,step5_future_time_natural="无",step5_future_action="无",
                  level_name="朋友",user_hobby_name=None,user_real_name=None,
                  step5_messages=bundle[1].business.messages,recent_conversations=[])
    prompt = await proc.text_prompt(inputs)
    assert proc.TEXT_RULES in prompt and "仅输出合法 JSON 数组" in prompt and "VOICE_PLAN_JSON" not in prompt


@pytest.mark.parametrize("raw",[
    json.dumps([voice("晚安")]), packed(text("晚安")), packed(voice("晚安"),tools=[]),
    packed(voice("晚安"),target_map={}), packed(voice("晚安"),{"type":"tool","content":"调用"}),
    packed(voice("晚安"),{**text("呀"),"speech_style":"gentle"}),packed(voice("晚安"),text(" ")),
    packed(voice("晚安",{"tool":"x"})), packed({**voice("晚安"),"extra":True}),
    packed(voice("晚安")).replace('"type":','"type":"voice","type":'),
    packed(voice("晚安")).replace('"messages":','"messages":[],"messages":'),
    packed(voice("晚安"),**{"metadata":{"type":"text"}}), packed(*[voice("晚安")]*6),
    packed(voice("晚安"),text("晚安")),packed(voice("晚安（轻声）")),packed(voice("[悲伤]晚安")),
    packed(voice("晚安😄")),packed(voice("晚安"+LINK)),packed(voice("晚安"),text("稍后补发语音"))])
async def test_reject_entire_voice_object(raw):
    choice = await reviewed(setup("晚安"),raw)
    assert choice.source=="original" and choice.items==(arrange.Item("voice","晚安","happy"),)


@pytest.mark.parametrize("prefix,style", [("正常读","happy"),("别开玩笑","playful"),("晚安","loud"),
                                         ("睡吧",None),("睡吧",["happy","sleepy"])])
async def test_unknown_or_conflicting_style_drops_style_only(prefix,style):
    choice = await reviewed(setup("晚安",context=plan(prefix)),packed(voice("晚安",style)))
    assert choice.source=="processed" and choice.items[0].speech_style=="natural"


@pytest.mark.parametrize("source,changed",[
    (ORIGINAL,"如果你有空，我周四下午三点陪你练习。"),(ORIGINAL,"我周三下午三点一定陪你练习。"),
    ("小王先到上海，再到杭州","小李先到上海，再到杭州"), ("到上海","到苏州"),
    ("先洗手，再吃饭","先吃饭，再洗手"),("差1.5米","差15米"),("剩十公斤","剩十斤"),
    ("周三不去","周三去"),("我试试看","我保证"),("不，去","去"),("不，去","不去")])
@pytest.mark.parametrize("path",["text","voice"])
async def test_semantic_change_keeps_original_only(path,source,changed):
    choice = await reviewed(setup(source,path=path,context=plan("你好",voice_consistency=True)),
        packed(voice(changed)) if path=="voice" else json.dumps([text(changed)]))
    assert choice.source=="original" and choice.items[0].content==source


async def test_no_invalid_permission_or_claim_or_unsafe_partial_success():
    result = await reviewed(setup("早安晚安",kind="voice_only"),packed(voice("早安"),text("晚安")))
    assert result.source=="original" and all(i.type=="voice" for i in result.items)
    result = await reviewed(setup("晚安","明早见"),packed(voice("晚安"),text("明早见")),
                            safety=AsyncMock(side_effect=[(False,"blocked"),(True,"")]))
    assert result.reason=="unsafe" and [m.content for m in result.items]==["晚安","明早见"]
    assert all(i.type=="text" for i in result.items)
    for claim in ("已恢复语音","接下来两小时只打字","已经帮你设限","已解除禁听"):
        for body in (claim,"明天见"):
            ctx,reply,d = setup(body,path="text",listening_state_action="restore")
            result = await reviewed((ctx,reply,replace(d,listening={"outcome":"unconfirmed"})),
                                    json.dumps([text(claim)]))
            assert result.reason=="listening_claim" and (not result.items)==(body==claim)


async def test_multiple_merge_split_and_copyable_information():
    for size in (3,5):
        raw = packed(*[voice(c) if n<size else text(c) for n,c in enumerate("甲乙丙丁戊")])
        answer = await reviewed(setup("甲乙丙丁戊"),raw)
        assert len(answer.items)==5 and sum(m.type=="voice" for m in answer.items)==size
    result = await reviewed(setup("你明天要早起","今晚别熬太晚了"),packed(voice("你明天还得早起呢，今晚别熬太晚啦。")))
    assert len(result.items)==1 and result.source=="processed"
    original = setup("明天确认。"+LINK)
    result = await reviewed(original,packed(voice("明天确认。"),text(LINK)))
    assert result.source=="processed" and result.items[1].content==LINK
    for wrong in (LINK+"a",LINK.upper(),LINK[:-1]):
        result = await reviewed(original,packed(voice("明天确认。"),text(wrong)))
        assert result.source=="original" and result.items[0].type=="text" and result.items[0].content.endswith(LINK)


@pytest.mark.parametrize("mapping,ok",[
    ({"t1":[1,2],"t2":[3]},True),({"t1":[1],"t2":[3]},False),({"t1":[1,2,3],"t2":[3]},False),
    ({"t1":[1,2]},False),({"t1":[1,2],"other":[3]},False),({"t1":[1,2],"t2":[4]},False),
    ({"t1":[3],"t2":[1,2]},False),({"t1":[True,2],"t2":[3]},False),({"t1":[2,1],"t2":[3]},False)])
async def test_target_maps_atomic_and_coverage(mapping,ok):
    ctx = plan("用语音说早安和晚安")
    original = setup("早安","晚安",context=ctx,voice_targets=[
        dict(kind="requested",message_id=201,span=[4,6],draft_positions=[1]),
        dict(kind="requested",message_id=201,span=[7,9],draft_positions=[2])])
    result = await reviewed(original,packed(voice("早"),voice("安"),text("晚安"),target_map=mapping))
    assert (result.source=="processed")==ok
    assert dict(result.target_map)==({"t1":(1,2),"t2":(3,)} if ok else {"t1":(1,),"t2":(2,)})
    merged = await reviewed(original,packed(voice("早安晚安"),target_map={"t1":[1],"t2":[1]}))
    assert merged.source=="processed" and dict(merged.target_map)=={"t1":(1,),"t2":(1,)}
    reversed_ = await reviewed(original,packed(voice("晚安早安"),target_map={"t1":[1],"t2":[1]}))
    assert reversed_.source=="original"


@pytest.mark.parametrize("original,process",[
    (("获悉你面试通过，我深感欣慰",),True),(("过啦？太好啦，真替你开心！",),False),
    (("好",),True),(("好"*55,),False),(("好"*58,),False),(("晚安","明天见"),False)])
async def test_n25_and_n28_dispatch_no_length_gate(original,process,controls):
    ctx,reply,d = setup(*original,context=plan("我面试过了"),path="voice" if process else "direct")
    client = AsyncMock()
    async def chat(*a, **kwargs):
        kwargs["before_send"]()
        return {"choices":[{"message":{"content":packed(voice(original[0]))}}]}
    client.chat_completion.side_effect = chat
    build = AsyncMock(return_value=arrange.voice_prompt(ctx,d,{"step5_messages":reply.business.messages,"level_name":"朋友"}))
    result = await proc.dispatch(reply,d.permission,datetime.utcnow()+timedelta(seconds=80),build,client=client)
    assert result.calls==client.chat_completion.await_count==int(process)
    if not process:
        selected = await arrange.review(ctx,reply,d,result,AsyncMock(return_value=(True,"")))
        assert [m.content for m in selected.items if m.type=="voice"]==list(original)
    controls.assert_not_awaited()


@pytest.mark.parametrize("reason",["unavailable","timeout","insufficient_time","empty","invalid_envelope"])
async def test_ambiguous_original_preserves_every_item_and_reason(reason):
    result = await reviewed(setup("明天见","一起回家"),reason=reason)
    assert [m.content for m in result.items if m.type=="text"]==["明天见","一起回家"]
    assert result.reason==reason and bool(result.technical)==(reason in ("timeout","unavailable","insufficient_time"))


@mysql
async def test_actual_staging_uses_approved_history_only_and_one_http_call(case,controls,monkeypatch):
    handle,ctx = await prepare(case,await submit(case,"面试通过的当前组"))
    ctx = replace(ctx,history=(HistoryMessage(42,"assistant","已交付对话",None,1),))
    checked = inspect_reply(response(*SOURCES,voice_request="auto"))
    d = await authorize(case[0],handle,ctx,checked,safe=True)
    payload = packed(voice("真的过了呀？太好啦！","happy"),text("明天上午十点前记得确认入职。"),text(LINK))
    requests = []
    def send(req):
        requests.append(json.loads(req.content)["messages"][0]["content"])
        return httpx.Response(200,json={"choices":[{"message":{"content":payload}}]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as http:
        monkeypatch.setattr(proc.llm_client,"_client",http)
        choice = await arrange.prepare_delivery(case[0],handle,ctx,checked,d,
            dict(level_name="朋友",step5_messages=checked.business.messages,
                 step5_inner_monologue="内部独白",recent_conversations=["未经筛选"]),
            AsyncMock(return_value=(True,"")))
    assert len(requests)==1 and "已交付对话" in requests[0] and "朋友" in requests[0]
    assert all(s not in requests[0] for s in ("消息ID","当前组","未经筛选","内部独白","仅输出合法 JSON 数组"))
    assert choice.source=="processed" and [m.type for m in choice.items]==["voice","text","text"]
    assert choice.items[0].speech_style=="happy" and choice.items[2].content==LINK
    async with case[0]() as db:
        data = (await db.get(ChatGroupAttempt,handle.generation_id)).delivery
    assert data["processing"]["calls"]==1 and data["arrangement"]["source"]=="processed"
    assert "入职" not in str(data)
    controls.assert_not_awaited()
