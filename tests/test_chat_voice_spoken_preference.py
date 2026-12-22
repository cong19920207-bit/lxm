"""语音转写中的话题、改口和普通闲聊多条原稿的交付。离线样例。"""
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from backend.services import chat_voice_arrangement as arrange, chat_voice_processing as proc
from backend.services import chat_voice_synthesis as synth
from backend.services.chat_voice_decision import authorize
from backend.services.chat_voice_delivery import prepare as deliver
from backend.services.chat_voice_reply import inspect_reply, verify_requirement
from tests.test_chat_voice_arrangement import packed, reviewed, setup, voice
from tests.test_chat_voice_decision import case, mysql, prepare, submit
from tests.test_chat_voice_delivery import Provider, cap, check, commit, credentials, published
from tests.test_chat_voice_processing import controls
from tests.test_chat_voice_reply import plan, response, verdict


SEVERAL = ("好呀，你再发几条语音给我呗，听着很放松。",)
GROUP = ("主要是我想听你说话。", "嗯，文字吧，给不了我那种感觉。", "所以我想听你用语音回我消息。")
LINES = ("好呀。", "我在呢。", "刚泡了杯茶。", "咱们聊会儿吧。")
CHANGED = packed(voice("好呀，我在呢。刚泡了杯咖啡。咱们聊会儿吧。"))


@pytest.mark.parametrize("words,kind,ref", [
    (SEVERAL, "prefer_voice", "你再发几条语音给我呗"),
    (GROUP, "prefer_voice", "所以我想听你用语音回我消息"),
    (GROUP[:2], "prefer_voice", "主要是我想听你说话"),
    (("打字吧，表达不出语气。",), "auto", None),
    (("文字吧，我现在不方便听。",), "text_only", "文字吧"),
    (("只发语音", "这条还是打字吧"), "text_only", "这条还是打字吧"),
    ((*GROUP,"算了，文字吧。"), "text_only", "文字吧"),
    (("她说，想听你用语音回我消息。",), "auto", None),
    (("她说的是「你再发几条语音给我呗」",), "auto", None),
    (("我不想听你用语音回我消息。",), "text_only", "我不想听你用语音回我消息"),
    ((*GROUP,"但这条还是打字吧。"), "text_only", "但这条还是打字吧"),
])
def test_spoken_intent_is_grounded_in_the_last_actual_directive(words, kind, ref):
    context = plan(*words)
    proof = verify_requirement(context, inspect_reply(response(voice_request="auto")))
    assert proof.voice_request == kind
    assert proof.independent == (ref is not None)
    if ref:
        (mid,start,end), = proof.refs
        assert next(m.body for m in context.turn.inputs if m.id==mid)[start:end] == ref


@pytest.mark.asyncio
@pytest.mark.parametrize("words", [SEVERAL, GROUP, ("请用语音回复我。",)])
async def test_changed_processing_uses_only_safe_original_voice_lines(words):
    bundle = setup(*LINES, context=plan(*words,voice_consistency=True), kind="prefer_voice")
    chosen = await reviewed(bundle, CHANGED)
    assert (chosen.source,chosen.reason) == ("original","changed_content")
    assert [m.type for m in chosen.items] == ["voice"] * len(LINES)
    assert [arrange.final_script(bundle[0],bundle[2],chosen,n) for n in range(1,5)] == list(LINES)
    rejected = await reviewed(bundle, CHANGED, safety=AsyncMock(return_value=(False,"blocked")))
    assert rejected.reason == "unsafe" and not rejected.items


@pytest.mark.asyncio
@pytest.mark.parametrize("words,lines", [
    (("随便聊聊。",), LINES),
    (("她说，你再发几条语音给我呗。",), LINES),
    (("用语音回复我，时间请用文字发我。",), ("没问题。","明天三点。")),
    (("用语音回复我，帮我写一份申诉。",), ("好的。","申请复核。")),
    (SEVERAL, ("好的。","https://example.com")),
    (SEVERAL, ("你好呀。","（微笑）")),
    (SEVERAL, ("好的。","【待办】明天交材料")),
])
async def test_no_blanket_conversion_of_ambiguous_or_written_replies(words,lines):
    result = await reviewed(setup(*lines,context=plan(*words,voice_consistency=True),kind="prefer_voice"),CHANGED)
    assert [(m.type,m.content) for m in result.items] == [("text",line) for line in lines]


@pytest.mark.asyncio
async def test_specific_greeting_only_allows_matched_lines():
    bundle = setup("晚安。","另一件事。",context=plan("用语音说晚安。"),kind="prefer_voice")
    result = await reviewed(bundle,CHANGED)
    assert [(m.type,m.content) for m in result.items] == [("voice","晚安。"),("text","另一件事。")]


@pytest.mark.asyncio
async def test_voice_preference_does_not_override_restriction_or_select_another_route():
    ctx, checked, decision = setup(*LINES,context=plan(*GROUP),kind="prefer_voice")
    for kwargs, reason in [({"restricted":True},"restricted"),({"reason":"reply_closed"},"reply_closed"),
                           ({"safe":False},"content_blocked")]:
        permission = verdict(checked,decision.request,plan=ctx,**kwargs)
        assert not permission.voice and permission.reason == reason
    text_reply = setup(*LINES,context=ctx,kind="prefer_voice",path="text",
                       remove=("speech_style","need_voice_processing"))
    assert text_reply[-1].permission.reason=="model_text"
    assert all(m.type=="text" for m in (await reviewed(text_reply)).items)
    fallback = await reviewed((ctx,checked,decision),reason="timeout")
    assert fallback.technical=="timeout" and all(m.type=="text" for m in fallback.items)


@mysql
@pytest.mark.asyncio
@pytest.mark.parametrize("words", [SEVERAL, GROUP])
@pytest.mark.parametrize("enabled", [False,True])
async def test_recordings_to_voice_media_with_one_processing_call(case, cap, controls, monkeypatch, words, enabled):
    for phrase in words:
        admission = await submit(case,phrase,voice=True)
    handle, ctx = await prepare(case,admission)
    ctx = replace(ctx,turn=replace(ctx.turn,capability=cap,templates={"voice_consistency_enabled":enabled}))
    assert [m.body for m in ctx.turn.inputs] == list(words)
    checked = inspect_reply(response(*LINES,voice_request="prefer_voice"))
    decision = await authorize(case[0],handle,ctx,checked,safe=True)
    assert decision.permission.route == "process"
    async def process(prompt, *, before_send, **options):
        before_send()
        return {"choices":[{"message":{"content":CHANGED}}]}
    polish = AsyncMock(side_effect=process)
    monkeypatch.setattr(proc.llm_client,"chat_completion",polish)
    safety = AsyncMock(return_value=(True,""))
    selection = await arrange.prepare_delivery(case[0],handle,ctx,checked,decision,
        {"step5_messages":checked.business.messages},safety)
    polish.assert_awaited_once()
    expected = LINES if enabled else ("好呀，我在呢。刚泡了杯咖啡。咱们聊会儿吧。",)
    assert selection.reason == ("changed_content" if enabled else "accepted")
    provider=Provider(*([1500]*len(expected)))
    monkeypatch.setattr(synth,"current_capability",AsyncMock(return_value=cap))
    monkeypatch.setattr(synth,"ChatTTS",lambda:provider)
    delivery = await deliver(case[0],handle,ctx,checked,decision,selection,safety)
    assert sorted(call[2] for call in provider.calls) == sorted(expected)
    assert await commit(delivery)=="success"
    saved = await check(case,delivery.attempt,["voice"]*len(expected))
    assert saved["processing"]["calls"] == 1
