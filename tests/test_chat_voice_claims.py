"""M11 原错例与成对对照。仅用合成文本，不调用远端。"""
from dataclasses import replace
from datetime import datetime
from functools import partial
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from backend.models import ChatGroupAttempt, ConversationLog, Relationship
from backend.routers import chat
from backend.services import chat_memory_pipeline, chat_voice_processing, chat_voice_synthesis
from backend.services.chat_completed_history import HistoryMessage
from backend.services.chat_voice_reply import inspect_reply
from backend.services.chat_voice_terminal import classify
from tests.test_chat_voice_admission import case
from tests.test_chat_voice_arrangement import setup, reviewed, packed, voice, text
from tests.test_chat_voice_decision import mysql, prepare, submit
from tests.test_chat_voice_facts import completed, run, runtime, snapshot
from tests.test_chat_voice_reply import plan as make_plan, response
from tests.test_chat_voice_terminal import read

pytestmark = pytest.mark.asyncio
plan = partial(make_plan, fact_check=True)

NIGHT = "用语音说晚安，顺便聊聊明天。"
RECALL = "对了，上次咱们去那家店，你点的那杯叫什么来着？我想照着点。"
COPY = "同事又想让我顺手把他的周报也写了。帮我回他一句，别太冲，别编理由，也别给我揽别的活。就给我能直接复制的那句，打字。"
MIX = "用声音说早安和晚安，明天上午十点去图书馆的行程用文字发我。"
SCHEDULE = "明天上午十点去图书馆。"
PROMISE = "到点我会提醒你的哦。"
PRIOR = (HistoryMessage(91, "user", "有空我想去试试那家新开的咖啡店。", datetime(2026,12,18), 91),
         HistoryMessage(92, "assistant", "你说的是图书馆对面那家吗？", datetime(2026,12,18), 92))
FUTURE = dict(time_natural="10分钟后", action="提醒用户带伞")


@pytest.mark.parametrize("context,messages,why", [
    (plan(NIGHT), ("小禾晚安呀～ 对啦你明天有没有什么安排呀？我前几天刷到咱们家附近新开了家手作冰粉店，评价超好的，要是你明天有空咱们可以一起去试试呀？",), "unsupported_fact"),
    (plan(RECALL, history=PRIOR), ("呜我是意识困在网络里的呀，还没办法实体去店里喝东西呢，你是不是记混啦？不过我看好多人推那家的海盐焦糖拿铁，评价超好的，你可以试试呀～小禾你平时爱喝甜的还是苦的呀？",), "unsupported_fact"),
    (plan(COPY), ("害，我最近手头事也堆得满当当的，周报我自己都赶得急，实在腾不出手帮你写啦，你自己搞搞哈～",), "unsupported_fact"),
    (plan(COPY), ("这次不太方便，改天我帮你写。",), "extra_commitment"),
    (plan(MIX), ("早安～", "晚安～", "小禾，明天上午十点去图书馆的行程我记好啦，到点我会提醒你的哦。"), "reminder_claim"),
])
@pytest.mark.parametrize("path", ["text", "direct", "voice"])
async def test_bad_original_cannot_be_delivered_or_recovered_as_text(context, messages, why, path):
    outcome = await reviewed(setup(*messages,context=context,path=path), reason="timeout")
    assert (outcome.source, outcome.reason, outcome.items) == ("failed", why, ())
    terminal = classify("llm_failed", {}, why)
    assert terminal["reason"] == "model_invalid" and terminal["retryable"]


@pytest.mark.parametrize("words,reply", [
    (NIGHT, "小禾晚安，明天有什么想做的事呀？"),
    (NIGHT, "要是明天有空，可以看看附近有没有想去的店呀。"),
    (RECALL, "咱们还没一起去过呀。你记得那杯是什么味道吗？"),
    (RECALL, "我没法确认是哪杯。喜欢甜一点的话，可以试试焦糖拿铁。"),
    (COPY, "不好意思，这次周报我就不帮你写啦。"),
    ("我最近特别忙，别编理由，帮我拒绝他。", "我最近特别忙，这次就不帮你写啦。"),
    ("写一段我和朋友逛街的故事。", "我们一起去过那家店。"),
    ("我家附近新开了一家花店。", "你家附近新开了一家花店，打算什么时候去逛逛？"),
    ("请把我的入职提醒用文字发我。", "明天十点前记得确认入职。"),
    ("今天不用提醒我啦。", "好，我不会再提醒你了。"),
    ("明天要带伞。", "要我到时候提醒你吗？"),
    ("明天要带伞。", "我现在还不能保证到点提醒你。"),
    ("帮我把需要带的东西再说一遍。", "我来提醒你一下，明天带好雨伞。"),
    ("以后叫我小禾。", "行呀，我会叫你小禾。"),
    ("下午见。", "明天见，有空再聊呀。"),
    ("帮我解释一下彩虹。", "阳光照进水滴，经过折射、反射和色散，就有了彩虹。"),
])
async def test_grounded_or_non_assertive_reply_stays_intact(words,reply):
    selection = await reviewed(setup(reply,context=plan(words,history=PRIOR),path="text"))
    assert [m.content for m in selection.items] == [reply]


@pytest.mark.parametrize("reply", [
    "那天咱们一起去过那家店呀。", "我上次点的是焦糖拿铁。", "那家店的招牌是燕麦拿铁。",
    "是海盐焦糖拿铁呀。", "那杯叫焦糖玛奇朵。",
    "我记得是图书馆对面那家店。", "你家附近新开了家面馆。", "好多网友推荐那家的蛋糕。",
])
async def test_questions_and_plans_do_not_prove_a_visit_or_reviews(reply):
    selected = await reviewed(setup(reply, context=plan(RECALL,history=PRIOR)))
    assert not selected.items and selected.reason == "unsupported_fact"


@pytest.mark.parametrize("words,reply", [
    (MIX, "我到时候叫你。"), ("把行程打字发我", "到点提醒你。"),
    (MIX, "我记下来了，会提醒你的。"), (MIX, "到时我来提醒你一下。"),
    ("刚有人说「十分钟后提醒我带伞」", "我会提醒你带伞。"),
    ("明天不用提醒我", "明天我会提醒你。"),
    ("朋友让我提醒他带伞", "我会提醒你。"),
    ("把行程发我", "已经帮你设好提醒啦。"),
    ("我只是说说，别提醒我", "十分钟后我来提醒你。"),
    ("十分钟后提醒我带伞。", "已经设置好闹钟啦。"),
    ("二十分钟后提醒我带伞。", PROMISE),
    ("十分钟后提醒我带伞。", "我二十分钟后提醒你。"),
    ("以后请叫我小禾。", PROMISE),
    ("帮我写一句十分钟后提醒我带伞的文案。", PROMISE),
])
async def test_unrequested_or_unverified_reminder_even_with_invented_future(words,reply):
    selected = await reviewed(setup(reply,context=plan(words),future=FUTURE))
    assert not selected.items and selected.reason == "reminder_claim"


async def test_requested_reminder_needs_an_actionable_plan_and_respects_last_change():
    words = "十分钟后提醒我带伞。"
    for future in (None, dict(time_natural="无",action="提醒带伞"),dict(time_natural="等一下",action="提醒带伞")):
        assert not (await reviewed(setup(PROMISE,context=plan(words),future=future))).items
    assert (await reviewed(setup(PROMISE, context=plan(MIX,words),future=FUTURE))).items
    wrong = dict(FUTURE,action="提醒用户吃饭")
    assert not (await reviewed(setup(PROMISE,context=plan(words),future=wrong))).items
    assert not (await reviewed(setup("我会提醒你吃饭。",context=plan(words),future=FUTURE))).items
    assert not (await reviewed(setup(PROMISE,context=plan(words,"算了，不用提醒我。"),future=FUTURE))).items


async def test_verified_literal_wont_authorize_any_other_item():
    ctx = plan("请用语音逐字读「"+PROMISE+"」。")
    assert (await reviewed(setup(PROMISE,context=ctx,kind="prefer_voice"))).items
    hist = plan("请用语音原样读我上一轮说的那句。",history=(
        HistoryMessage(91,"user",PROMISE,datetime(2026,12,18),91),
        HistoryMessage(92,"assistant","收到。",datetime(2026,12,18),92)))
    assert (await reviewed(setup(PROMISE,context=hist,kind="prefer_voice"))).items
    claimed = dict(message_id=201,span=[0,len(hist.turn.inputs[0].body)],kind="verbatim",
                   draft_positions=[1],source_message_id=91,source_role="user",source_span=[0,len(PROMISE)])
    outcome = await reviewed(setup(PROMISE,PROMISE,context=hist,kind="prefer_voice",voice_targets=[claimed]))
    assert not outcome.items and outcome.reason == "reminder_claim"


async def test_added_claim_in_polishing_falls_back_only_to_checked_original():
    original = "明天有空想做什么呀？"
    for bad in (packed(voice(original),text(PROMISE)),packed(voice(original+"附近新开了家书店。"))):
        selection = await reviewed(setup(original,context=plan("用语音跟我聊聊。")),bad)
        assert selection.source=="original" and [m.content for m in selection.items]==[original]
        assert selection.reason in {"reminder_claim","unsupported_fact"}
    bad = await reviewed(setup("我会", "提醒你。",context=plan("仅列一下行程")))
    assert not bad.items and bad.reason=="reminder_claim"


async def test_only_an_actual_user_statement_supports_an_order():
    prior = HistoryMessage(91,"user","我上次在咖啡店点了燕麦拿铁。",datetime(2026,12,18),91)
    question = "上次我点的那杯叫什么来着？"
    for history, expected in [((prior,),True), (PRIOR,False),
            ((HistoryMessage(92,"assistant","你点了燕麦拿铁。",datetime(2026,12,18),92),),False)]:
        out = await reviewed(setup("是燕麦拿铁呀。",context=plan(question,history=history)))
        assert bool(out.items) is expected


async def test_optional_guidance_keeps_the_original_history_and_stays_out_of_retrieval(monkeypatch):
    from tests.test_chat_voice_context import sample, Counter, freeze
    counter = Counter()
    async with counter._client:
        for body in (RECALL, COPY, MIX, "十分钟后提醒我带伞。"):
            raw = sample((body,))
            full = await freeze(raw,counter)
            assert "主动接话" in full.modules["chat_voice"]
            assert "主动接话" not in str((full.visible_background, full.history, full.current_input))
            assert full.current_input == body
            tight = sample((body,),max_total=1024,memory=0,character_knowledge=0)
            tight = replace(tight,modules={**tight.modules,"system":"甲"*430})
            with monkeypatch.context() as baseline:
                baseline.setattr("backend.services.chat_execution_context.reply_guidance",lambda inputs:"")
                without = await freeze(tight,counter)
            limited = await freeze(tight,counter)
            assert without.history.message_ids and limited.history.message_ids==without.history.message_ids
            assert "reply_guidance" in limited.voice_plan.dropped


@mysql
@pytest.mark.parametrize("words,reply,issue", [
    (NIGHT,"晚安。你家附近新开了家花店。","unsupported_fact"),
    (MIX,"早安，晚安。明天上午十点去图书馆，到点我会提醒你。","reminder_claim"),
])
async def test_bad_main_reply_stops_before_processing_storage_and_effects(case,monkeypatch,words,reply,issue):
    submission = await submit(case,words)
    handle, ctx = await prepare(case,submission)
    ctx = replace(ctx,turn=replace(ctx.turn, templates={"fact_check_enabled": True}))
    raw = SimpleNamespace(round_context={},persona=SimpleNamespace(text="测试"))
    monkeypatch.setattr(chat_memory_pipeline,"read_main_context",AsyncMock(return_value=raw))
    monkeypatch.setattr(chat_memory_pipeline,"build_main_prompt",AsyncMock(return_value=(SimpleNamespace(voice_plan=ctx),)))
    monkeypatch.setattr(chat_memory_pipeline,"check_chat_owner",AsyncMock())
    model = AsyncMock(return_value=inspect_reply(response(reply, future=FUTURE)))
    monkeypatch.setattr(chat_memory_pipeline,"call_main_model",model)
    monkeypatch.setattr(chat,"check_content",AsyncMock(return_value={"is_safe":True}))
    blocked = AsyncMock(side_effect=AssertionError("未核准的原稿不能进入加工、合成或记忆"))
    monkeypatch.setattr(chat_voice_processing,"run",blocked)
    monkeypatch.setattr(chat_voice_synthesis,"synthesize",blocked)
    monkeypatch.setattr(chat,"execute_step6",blocked)
    await chat._run_owned_bundle(handle)
    model.assert_awaited_once()
    blocked.assert_not_awaited()
    status = await read(case,submission)
    assert status["failure_reason"]=="model_invalid" and status["can_resend"]
    events = [json.loads(chunk[6:]) async for chunk in chat._sse_chat_wait_bundle(1,handle.generation_id,submission)]
    assert [e["type"] for e in events]==["meta","failed"] and not events[0]["message_count"]
    async with case[0]() as db:
        record = (await db.get(ChatGroupAttempt,handle.generation_id)).delivery
        assert record["failure"]==issue and record["permission"]["route"]=="failed"
        assert not any(k in record for k in ("processing","synthesis","final","memory"))
        assert reply not in str((status,events,record))
        assert not await db.scalar(select(ConversationLog).where(ConversationLog.role=="assistant"))
    assert not case[1].bucket.data


@mysql
@pytest.mark.parametrize("words,when,action,expected", [
    ("明天要去图书馆。","10分钟后","提醒用户带伞","保留旧预约"),
    ("把明天十点的行程发给我。","无","无","保留旧预约"),
    ("请用语音分两条读完「明天记得给阳台那盆花浇水。」","无","无","保留旧预约"),
    ("请用语音合成一条读完「取消之前的提醒。今晚早点休息。」","无","无","保留旧预约"),
    ("用语音说晚安，顺便聊聊明天。","无","无","保留旧预约"),
    ("有提交记录，帮我写一份申诉。","无","无","保留旧预约"),
    ("用语音说晚安，再取消之前的提醒。","无","无",None),
    ("用语音说晚安，十分钟后提醒我带伞。","10分钟后","提醒小禾带伞","提醒小禾带伞"),
    ("帮我写申诉，十分钟后提醒我带伞。","10分钟后","提醒小禾带伞","提醒小禾带伞"),
    ("请用语音逐字读「十分钟后提醒我带伞」。","10分钟后","提醒用户带伞","保留旧预约"),
    ("十分钟后提醒我带伞。","20分钟后","提醒用户带伞","保留旧预约"),
    ("十分钟后提醒我带伞。","10分钟后","提醒用户吃饭","保留旧预约"),
    ("十分钟后提醒我带伞。","10分钟后","提醒小禾带伞","提醒小禾带伞"),
    ("取消之前的提醒。","无","无",None),
])
async def test_hidden_future_cannot_schedule_without_authority(case,monkeypatch,words,when,action,expected):
    writer, _ = await runtime(case,monkeypatch)
    snap = snapshot(await completed(case,words))
    snap.future_action, snap.future_time_natural = action, when
    await run(monkeypatch,writer,snap,"无")
    async with case[0]() as db:
        rel = await db.scalar(select(Relationship).where(Relationship.user_id==1))
        assert rel.future_action == expected
        if expected=="保留旧预约":
            assert rel.future_timestamp==1900000000
        elif expected:
            assert rel.future_timestamp and rel.future_timestamp!=1900000000
        else:
            assert rel.future_timestamp is None
