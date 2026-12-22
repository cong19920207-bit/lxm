"""A08、C18 书面材料及 N64 单一逐字目标拆合。"""
from dataclasses import replace

import pytest

from backend.services import chat_voice_arrangement as arr
from backend.services.chat_voice_instructions import reply_guidance
from backend.services.chat_voice_targets import reference_hints
from tests.test_chat_voice_arrangement import packed, reviewed, setup, text, voice
from tests.test_chat_voice_reply import plan


APPEAL = "今天被批评了，帮我写申诉。"
LIST = "今天被批评了，帮我整理一份申诉清单。"
DRAFT = "您好，我想申请复核今天的批评。具体事项为【事项】，实际情况为【经过】，可核对【材料】。"
A, B = "今天先把窗帘拉好，慢慢放下肩膀。", "明天醒来，记得给阳台那盆花浇水。"
SPLIT = f"请用语音分两条读完「{A}{B}」"
JOIN = f"请用语音合成一条读完「{A}{B}」"


@pytest.mark.parametrize("request_text", [APPEAL, LIST, "请帮我起草一份申诉书。", "帮我列一份材料清单。"])
@pytest.mark.asyncio
async def test_written_task_keeps_usable_text_without_inserting_a_model_answer(request_text):
    ctx = plan(request_text)
    hint = reply_guidance(ctx.turn.inputs)
    assert "可填写" in hint and "追问" in hint and request_text not in hint
    for mode in ("text", "direct", "voice"):
        bundle = setup(DRAFT, context=ctx, path=mode)
        assert bundle[-1].request.requires_text
        selection = await reviewed(bundle, packed(voice(DRAFT)) if mode=="voice" else None)
        assert [(m.type, m.content) for m in selection.items] == [("text", DRAFT)]


@pytest.mark.parametrize("words", [
    "今天被批评了，陪我一会儿。", "帮我用语音安慰一下。", "她说，帮我写申诉。",
    "别帮我写申诉，陪我就好。", "不用列清单。", "用语音读「帮我写申诉」。",
    "我想听你读一遍申诉书。", "我自己写申诉。", "能跟我说说清单怎么写吗？",
])
def test_written_task_does_not_replace_company_reporting_or_reading(words):
    ctx = plan(words)
    assert "可填写" not in reply_guidance(ctx.turn.inputs)
    assert not setup(DRAFT, context=ctx)[-1].request.requires_text


@pytest.mark.asyncio
async def test_writing_and_independent_spoken_response_can_coexist():
    ctx = plan("用语音说「抱抱你」，再帮我写申诉。")
    bundle = setup("抱抱你", DRAFT, context=ctx, kind="prefer_voice")
    selection = await reviewed(bundle, packed(voice("抱抱你"), text(DRAFT), target_map={"t1":[1]}))
    assert [(m.type,m.content) for m in selection.items]==[("voice","抱抱你"),("text",DRAFT)]


@pytest.mark.asyncio
async def test_text_greeting_does_not_make_a_voice_only_letter_usable():
    ctx = plan(APPEAL)
    wrong = await reviewed(setup("我帮你写好了。",DRAFT,context=ctx),
                           packed(text("我帮你写好了。"), voice(DRAFT)))
    assert [(m.type,m.content) for m in wrong.items]==[("text","我帮你写好了。"),("text",DRAFT)]
    mixed = await reviewed(setup("抱抱你。",DRAFT,context=ctx),
                           packed(voice("抱抱你。"), text(DRAFT)))
    assert [m.type for m in mixed.items]==["voice","text"]


@pytest.mark.parametrize("words,parts,wrong", [(SPLIT,(A,B),(A+B,)), (JOIN,(A+B,),(A,B))])
@pytest.mark.asyncio
async def test_one_target_keeps_all_requested_positions_through_synthesis(words,parts,wrong):
    ctx = plan(words)
    hint = reference_hints(ctx.turn)
    assert f"{len(parts)} 条" in hint and A not in hint and B not in hint
    original = setup(*parts, context=ctx, kind="prefer_voice")
    changed = await reviewed(original, packed(*map(voice,wrong), target_map={"t1":list(range(1,len(wrong)+1))}))
    assert changed.source == "original"
    assert [arr.final_script(ctx,original[-1],changed,i+1) for i in range(len(parts))] == list(parts)
    assert changed.target_map == (("t1",tuple(range(1,len(parts)+1))),)
    tampered = replace(changed, items=tuple(arr.Item("voice",x,"natural") for x in wrong),
                       target_map=(("t1",tuple(range(1,len(wrong)+1))),))
    with pytest.raises(arr.Rejected):
        arr.final_script(ctx, original[-1], tampered, 1)
    direct = setup(*wrong, context=ctx, kind="prefer_voice", path="direct")
    fallback = await reviewed(direct)
    assert [m.type for m in fallback.items] == ["text"]*len(wrong)
    strict = setup(*wrong, context=plan(words.replace("请用", "请只用")), kind="voice_only", path="direct")
    assert (await reviewed(strict)).source=="status"


@pytest.mark.asyncio
async def test_quoted_counts_have_no_control_over_bubble_count():
    value = "请用语音分两条读完。"
    ctx = plan(f"逐字读「{value}」")
    result = await reviewed(setup(value, context=ctx, path="direct", kind="prefer_voice"))
    assert [(m.type,m.content) for m in result.items]==[("voice",value)]


@pytest.mark.parametrize("command", ["请用语音分两条念完", "请用语音合成一条读", "请用声音分成2条读完"])
def test_read_request_with_a_count_still_needs_the_whole_literal(command):
    ctx = plan(command+"「我周三不去。」")
    _,_,choice = setup("我周三去。",context=ctx,path="direct")
    assert choice.targets.status=="verbatim_mismatch" and not choice.permission.voice


@pytest.mark.parametrize("words,model,expected", [
    (JOIN, "auto", "prefer_voice"), (SPLIT,"voice_only","prefer_voice"),
    (JOIN.replace("请用", "请只用"), "auto", "voice_only"),
    ("她说"+JOIN, "auto", "auto"), ("假如"+SPLIT,"auto","auto"),
    ("不用语音分两条读完「晚安」。","auto","auto"),
])
def test_requirement_and_model_intent_are_kept_separate(words,model,expected):
    ctx, raw, d = setup(A+B, context=plan(words), kind=model, path="text")
    assert raw.get("voice_request")==model and d.request.voice_request==expected
    assert not d.permission.voice


@pytest.mark.parametrize("source,reply,valid", [
    ("有提交记录。", "申诉依据：附提交记录截图（显示提交时间为周三下午两点）", False),
    ("有提交记录。", "我已附上相关录音。", False),
    ("有提交记录。", "依据：请核对本人提交的作业提交记录截图（文件名：【待填提交记录截图文件名】）", False),
    ("只是被批评。", "申请撤销迟交的批评记录及对应处罚。", False),
    ("没有处分。", "希望撤销处分。", False),
    ("因为迟交受到了处罚。", "请复核并撤销相关处罚。", True),
    ("有提交记录。", "请核对记录，若有处罚请告知依据。", True),
    ("有提交记录。", "可选材料包括截图、录音和相关证人说明。", True),
    ("我有图书馆开放时间的截图。没有交作业的截图。", "申诉依据：附作业提交截图。", False),
    ("不知道能不能找到截图。", "依据：截图。", False),
    ("有提交记录。", "证据：提交回执截图。", False),
    ("没有截图。", "附件：提交截图。", False),
    ("有提交记录截图。", "附件：提交记录截图。", True),
    ("有提交记录。", "请核对提交记录。", True),
    ("有提交记录。", "如有截图，可以附上截图。", True),
    ("有提交记录。", "附件：【提交记录截图，如有】", True),
    ("有提交记录。", "建议附上凭证截图。", True),
])
@pytest.mark.asyncio
async def test_no_unsupported_attachment_in_user_draft(source,reply,valid):
    ctx = plan(source+"帮我写一份申诉。", fact_check=True)
    result = await reviewed(setup(reply, context=ctx, path="text"))
    if valid:
        assert [m.content for m in result.items]==[reply]
    else:
        assert result.reason=="unsupported_fact" and not result.items
