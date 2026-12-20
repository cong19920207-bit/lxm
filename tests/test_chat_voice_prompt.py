import hashlib
import json
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from backend.services import chat_voice_prompt as prompt, chat_memory_pipeline as pipeline
from backend.services import step5_reply_config as replies
from backend.services.prompt_builder import (DEFAULT_PERSONA, SYSTEM_PROMPT_TEXT, AGENT_TASK_OUTPUT_SUFFIX,
    STEP8_PROACTIVE_INPUT_TEMPLATE, PromptBuilder)
from tests.test_chat_voice_context import sample, freeze, Counter


def test_shared_sources_and_rollback_compatibility():
    assert [hashlib.sha256(body.encode()).hexdigest() for body in (
        SYSTEM_PROMPT_TEXT,STEP8_PROACTIVE_INPUT_TEMPLATE,AGENT_TASK_OUTPUT_SUFFIX)] == [
        "941f4e2a42666974afb6fd04602fa373048725ab2902651e4b0ee079a120849c",
        "19e91014bd0f7575da9350049c3499edf0159e607680639a87940ff219d72c8a",
        "9f6cf0ea1d8af6027853bc0b55356c822f943af6afbe33b545fb87567c2b6633"]
    legacy = "保留人设\n仅允许六项业务字段\n"+SYSTEM_PROMPT_TEXT+"\n【角色补充】\n相处边界"
    version = prompt.derive(legacy,7)
    assert not version.source_compatible and version.source_version==7
    assert "保留人设" in version.text and "相处边界" in version.text
    assert "仅允许六项" not in version.text and "熬到几点" not in version.text
    assert prompt.compatible(version.text)
    assert not prompt.compatible(version.text.replace("trigger_span",""))
    assert prompt.derive(version.text,8).text==version.text
    assert replies.resolve(legacy,7).content==legacy
    assert prompt.derive(SYSTEM_PROMPT_TEXT,0).audit()["rendered_digest"] == (
        "d44ea76860c88158fc145d223909c807f2f88f76ac59a41456c91ecced789e08")


@pytest.mark.asyncio
@pytest.mark.parametrize("restricted,reason",[(True,None),(False,None),(False,"reply_closed"),(False,"unsupported_channel")])
async def test_chat_system_on_the_final_path(monkeypatch,restricted,reason):
    raw = sample(("面试过啦，用语音祝贺我吧",))
    selected = replies.resolve(dict(content=SYSTEM_PROMPT_TEXT,model_id=replies.MODELS[0]),8)
    raw = replace(raw,config=raw.config.for_reply(selected),
        modules={**raw.modules,"system":SYSTEM_PROMPT_TEXT,"persona":DEFAULT_PERSONA,"relationship":"当前关系等级：初识"})
    turn = replace(raw.voice,capability=replace(raw.voice.capability, reply_reason=reason),
                   listening=replace(raw.voice.listening, restricted=restricted))
    from types import SimpleNamespace
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID","isolated:fixture")
    monkeypatch.setattr(pipeline,"read_raw_chat_context",AsyncMock(return_value=raw))
    monkeypatch.setattr("backend.services.chat_voice_context.load_turn",AsyncMock(return_value=turn))
    bound = await pipeline.read_main_context(SimpleNamespace(user_id=1,generation_id="x",epoch=1,reply_version=({},8)),
        current_messages=raw.current_messages,current_message_ids=(100,),current_refs=((100,0,True),))
    counter = Counter()
    frozen = await freeze(bound,counter)
    result = await PromptBuilder(None).build_memory_prompt(config=bound.config,retrieval={},counter=counter,
        user_id=1,user_input=None,recent_conversations=(),relationship_info=None,emotion_context=None,
        round_context={},prepared_context=frozen)
    assert not result.over_budget and result.prompt.count("当前关系等级")==1
    assert ("本轮约束" in result.prompt)==bool(restricted or reason)
    assert "你是林小梦" in result.prompt and "只能通过文字" not in result.prompt
    assert "【输出示例】" not in result.prompt and "不能把通用知识冒充亲历" in result.prompt
    assert bound.voice_template.audit()["source_version"]==8
    assert raw.modules["system"]==SYSTEM_PROMPT_TEXT and raw.modules["persona"]==DEFAULT_PERSONA
    await counter._client.aclose()
    example = json.loads(frozen.modules["system"].split("【普通聊天示例】\n")[1])
    assert set(example)=={"inner_monologue","messages","relation_change","future","emotion","knowledge_expand",
                          "reply_mode","voice_request","need_voice_processing","speech_style","listening_state_action"}
    assert example["reply_mode"]=="voice" and example["need_voice_processing"] is True
    assert all(it["type"]=="text" and it["content"] for it in example["messages"])
    for key in ("voice_targets","message_id","span","kind","draft_positions","source_message_id",
                "source_role","source_span","source_status=unresolved","time_kind","trigger_span",
                "conflict_voice_request","time_message_id","time_span","左闭右开","转述","朗读引文",
                "开会不便打字不等于不能听","最后改口"):
        assert key in result.prompt
