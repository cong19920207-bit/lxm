"""M11 申诉复核。确认有一份记录不等于确认其载体、已随信附上或已受处罚。"""
from datetime import datetime
from functools import partial
import json

import pytest

from backend.services.chat_completed_history import HistoryMessage
from backend.services.chat_voice_instructions import reply_guidance
from tests.test_chat_voice_arrangement import reviewed, setup, text
from tests.test_chat_voice_reply import plan as make_plan


plan = partial(make_plan, fact_check=True)
FACTS = "因迟交读书笔记被批评。截止是周三下午三点，我周三下午两点就提交了，有提交记录。"
REQUEST = "帮我写一份申诉。"
CORRECT = "请复核迟交批评。截止是周三下午三点，我周三下午两点已提交读书笔记。请核对提交记录。"


@pytest.mark.parametrize("wording", [
    "帮我写一封申诉信。", "请帮我写一份申诉。", "帮我写份申诉稿吧。",
    "帮我写一份关于迟交的申诉书。", "帮我写个申诉，直接给我文字。",
])
def test_grounded_prompt_keeps_facts_in_the_user_message(wording):
    hint = reply_guidance(plan(FACTS, wording).turn.inputs)
    assert "核对" in hint and "提交" in hint and "截止" in hint
    assert all(word not in hint for word in ("读书笔记", "周三", "三点", "两点"))


@pytest.mark.parametrize("bad", [
    "附件：提交记录。", "我已附上提交凭证。", "提交记录截图显示本人在截止前提交。",
    "提交记录见附件。", "提交记录已作为附件。", "附：提交记录。", "我已把提交记录附在文末。",
    "申诉依据：提交回执，详见附件。", "本次提交记录截图见附件。",
    "有系统提交记录可以佐证。", "请核对平台的提交记录。", "有教务系统的提交记录。",
    "希望复核所扣的五分。", "请核对提交记录，并撤销扣分。",
    "我可以提供提交记录截图。", "请核对提交记录截图。", "请撤销相关处分。",
    "我因此被扣了三分。", "我已遭到处罚。", "我已被罚款。", "我收到书面警告。",
    "建议你先检查一遍。\n申诉依据：截图。", "如果需要我可以再调整。\n附件：提交记录截图。",
    "提交时间为周三下午三点。", "截止时间为周三下午两点。", "截止是周四下午三点。",
    "我于周三15:00完成提交。", "本人于周三上午两点提交了读书笔记。",
    "我已于周三下午两点半提交。", "本人在周三下午两点提交了读书笔记，超过截止时间。",
])
@pytest.mark.asyncio
async def test_unsupported_fact_or_reversed_time_rejects_whole_draft(bad):
    result = await reviewed(setup("我帮你整理好了。",bad,context=plan(FACTS+REQUEST),path="text"))
    assert result.reason=="unsupported_fact" and not result.items


@pytest.mark.parametrize("extra,body", [
    ("", CORRECT),
    ("", "实际提交时间为周三14:00，截止时间为周三15:00，请核实。"),
    ("", "在周三下午三点的截止时间前，我于周三下午两点完成提交。"),
    ("", "本人于截止前的周三下午两点完成提交。"),
    ("", "提交记录可供查询，不用附在文末。"),
    ("", "提交记录未作为附件。"),
    ("提交记录见附件。", "附：提交记录。"),
    ("", "周三下午两点提交，提前了一小时。未受到处分。"),
    ("", "如需补充，可提供已有记录，截图可选。"),
    ("", "申请复核。附件：【如有相关证明请填写】"),
    ("", "请核对提交记录，不必附截图。"),
    ("我已经附上了提交记录。", "已附上提交记录，请复核。"),
    ("有系统提交记录。", "系统提交记录可供核查。"),
    ("没有截图，也没被扣分。", "目前没有提交截图，也还没有因此被扣分。"),
    ("没有截图。", "我暂未保存提交截图。"),
    ("我有提交记录截图。", "请核对我的提交记录截图。"),
    ("我被扣了三分，有提交记录截图。", "请复核扣分，并查看提交记录截图。"),
    ("我受到了处分。", "请复核并撤销处分。"),
    ("我说错了，实际提交时间是周三下午一点。", "我于周三下午一点提交，请核实。"),
    ("先前误说周三下午一点提交。实际是周三下午两点提交。",
     "我先前误表述为周三下午一点提交，实际是周三下午两点提交。"),
])
@pytest.mark.asyncio
async def test_supported_statements_are_not_rewritten(extra,body):
    output = await reviewed(setup(body,context=plan(FACTS+extra+REQUEST),path="text"))
    assert [(m.type,m.content) for m in output.items]==[("text",body)]


@pytest.mark.parametrize("source", [
    "我有图书馆开放时间的截图。", "我不确定有没有提交截图。", "我没留截图。",
    "我有一张截图，后来弄丢了这张截图。", "同学说他有提交截图。", "如果有提交截图就好了。",
    "我有提交记录截图，刚才说错了，其实没有截图。", "别写提交记录截图。", "没说我有截图。",
])
@pytest.mark.asyncio
async def test_only_confirmed_related_evidence_counts(source):
    result = await reviewed(setup("申诉依据：附提交记录截图。",context=plan(FACTS,source,REQUEST),path="text"))
    assert result.reason=="unsupported_fact" and not result.items


@pytest.mark.parametrize("source,reply", [
    ("我被扣了三分。","请复核本次扣五分的处理。"),
    ("我被扣了三分。","申请复核5分的扣除。"),
    ("没有提交截图。","我有提交截图可以佐证。"),
    ("我没有截图。", "我没有迟交且已附上截图。"),
    ("之前说周三下午一点提交是误报，实际提交时间是周三下午两点。","我于周三下午一点提交。"),
    ("", "原截止时间为周三下午两点，我在周三下午三点提交。"),
    ("", "我于周三下午三点提交，截止是周三下午两点。"),
    ("", "我在周三下午两点提交了，截止时间是周三下午三点。另附系统截图。"),
    ("", "请核对提交记录，申请重新核算扣分。"),
])
@pytest.mark.asyncio
async def test_correction_is_not_authorization_for_other_claims(source,reply):
    result = await reviewed(setup(reply,context=plan(FACTS+source+REQUEST),path="text"))
    assert result.reason=="unsupported_fact" and not result.items


@pytest.mark.asyncio
async def test_correcting_a_book_report_date_does_not_request_historical_reading():
    ctx = plan(FACTS+"之前说一点是误报，实际是两点。"+REQUEST)
    output = await reviewed(setup(CORRECT,context=ctx,path="text"))
    assert [m.content for m in output.items]==[CORRECT]
    actual = plan("请用语音朗读我上一条说的读书笔记。")
    assert setup("猜测内容。",context=actual,path="direct")[-1].targets.status=="unresolved"


@pytest.mark.asyncio
async def test_prior_topic_or_assistant_suggestion_cannot_authorize_new_attachment():
    history = tuple(HistoryMessage(n,role,line,datetime(2026,12,18),n) for n,role,line in (
        (91,"user","我有图书馆的开放时间截图。"), (92,"assistant","也许你有提交记录截图。")))
    ctx = plan(FACTS+REQUEST,history=history)
    invalid = "附提交记录截图，申请复核。"
    result = await reviewed(setup(invalid,context=ctx,path="text"))
    assert result.reason=="unsupported_fact" and not result.items
    changed = await reviewed(setup(CORRECT,context=ctx,path="text"), json.dumps([text(invalid)]))
    assert changed.source=="original" and [m.content for m in changed.items]==[CORRECT]
    assert changed.reason=="unsupported_fact"
