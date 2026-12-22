import hashlib
import os
import time
from dataclasses import replace
from datetime import datetime, timezone
from types import MappingProxyType

import pytest
from backend.services.chat_completed_history import CompletedRound, HistoryCandidates, HistoryMessage
from backend.services.chat_execution_context import ExecutionIdentity, RawChatContext, freeze_chat_context
from backend.services.memory_prompt_builder import PromptBudgetExceeded, compose
from backend.services.memory_token_budget import BudgetUnverified, OfficialTextCounter
from backend.services.prompt_builder import ResolvedPersona, PromptBuilder
from tests.test_memory_prompt_selection import Counter, cfg


def synthetic_context(**budgets):
    conf = cfg(**budgets)
    now = datetime(2026,1,1,tzinfo=timezone.utc)
    rounds = tuple(CompletedRound(str(i), "legacy_round_id", (
        HistoryMessage(i*2-1,"user",f"测试问题{i}",now,i*2-1),
        HistoryMessage(i*2,"assistant",f"测试回答{i}",now,i*2))) for i in range(1, 4))
    modules = dict(system="合成系统", persona="合成人设", user_nickname="合成昵称",
                   relationship="合成等级", emotion="", time_activity="合成时间")
    return RawChatContext(ExecutionIdentity("chat","test",1),conf,ResolvedPersona("合成人设","default",None,()),
        now,MappingProxyType({"character_purpose":"隐藏"}),MappingProxyType(modules),"合成等级",
        HistoryCandidates(rounds,0),("合成输入",),())


async def freeze(raw, counter):
    return await freeze_chat_context(raw,counter,deadline=time.monotonic()+30)


@pytest.mark.asyncio
async def test_maximal_complete_suffix_and_frozen_visibility():
    raw = synthetic_context(max_total=1800, recent_chat=95, relationship=4, memory=300,character_knowledge=300)
    raw = replace(raw,modules={**raw.modules,"relationship":"陌生等级" + "已被移除的事实"*12})
    context = await freeze(raw,Counter())
    assert context.history.message_ids == (5,6)
    expected = '【最近对话】\n[2026-01-01 08:00:00] 用户："测试问题3"\n[2026-01-01 08:00:00] 林小梦："测试回答3"'
    assert context.history.rendered_text == context.modules["recent_chat"] == expected
    assert context.history.digest == hashlib.sha256(expected.encode()).hexdigest()
    assert context.visible_background["relationship"] == "陌生等级"
    assert "隐藏" not in "".join(context.visible_background.values())
    assert "已被移除" not in "".join(context.visible_background.values())
    assert context.fixed_prompt_tokens == len(compose(context.modules))
    assert context.history.rendered_tokens == len(expected)
    assert context.history.first_message_time.hour == context.history.last_message_time.hour == 8


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["system", "persona"])
async def test_complete_fixed_module_checked_against_its_own_limit(name):
    raw = synthetic_context(system=4, persona=4)
    assert (await freeze(raw, Counter())).modules[name] == raw.modules[name]
    with pytest.raises(PromptBudgetExceeded) as blocked:
        await freeze(replace(raw, modules={**raw.modules, name: raw.modules[name] + "字"}), Counter())
    measurement = blocked.value.measurement
    assert (measurement["module"], measurement["module_tokens"], measurement["module_limit"]) == (name, 5, 4)


@pytest.mark.asyncio
async def test_shrink_retrieval_reserve_only_and_preserve_long_persona():
    raw = synthetic_context(max_total=1024)
    raw = replace(raw,modules={**raw.modules,"persona":"人"*700})
    context = await freeze(raw,Counter())
    assert not context.history.message_ids and context.modules["persona"] == "人"*700
    assert context.fixed_prompt_tokens + 64 + context.retrieval_reserve == 1024
    assert 0 < context.retrieval_reserve < 1500
    with pytest.raises(PromptBudgetExceeded):
        await freeze(replace(raw,modules={**raw.modules,"persona":"人"*1100}),Counter())


@pytest.mark.asyncio
async def test_overflow_keeps_latest_message_before_history_and_optional_background():
    raw = synthetic_context(max_total=1024, relationship=1200, user_input=6, memory=1, character_knowledge=1)
    messages = ("完整的前一条", "我的\n问题")
    raw = replace(raw, modules={**raw.modules, "relationship": raw.relationship_core + "长"*1000},
                  current_messages=messages)
    context = await freeze(raw, Counter())
    assert context.visible_background["relationship"] == raw.relationship_core
    assert context.reply_input_truncated and context.current_input == context.modules["user_input"] == messages[-1]
    assert context.current_input_start == len(messages[0])+1


@pytest.mark.asyncio
async def test_message_boundaries_and_single_oversized_message():
    newest = "最新\n问题"
    suffix = "中间\n正文\n" + newest
    raw = synthetic_context(user_input=len(PromptBuilder.render_user_input(suffix)))
    context = await freeze(replace(raw,current_messages=("应丢弃的旧消息","中间\n正文",newest)), Counter())
    assert context.current_input == suffix and context.modules["user_input"] == PromptBuilder.render_user_input(suffix)
    assert context.current_input_start == len("应丢弃的旧消息\n")
    raw = synthetic_context(user_input=4)
    context = await freeze(replace(raw,current_messages=("之前","很长的一条文本店名是啥")), Counter())
    assert context.current_input == context.modules["user_input"] == "店名是啥" and context.reply_input_truncated


@pytest.mark.asyncio
async def test_reject_unverified_counter_and_expired_deadline():
    raw = synthetic_context()
    with pytest.raises(BudgetUnverified):
        await freeze(raw,object())
    with pytest.raises(TimeoutError):
        await freeze_chat_context(raw,Counter(),deadline=time.monotonic()-1)


@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv("RUN_DIALOGUE_COUNTER_TEST") != "1", reason="requires authenticated Ark tokenization")
async def test_real_official_counts_select_largest_whole_suffix():
    from backend import config
    raw = synthetic_context(max_total=1600, recent_chat=90, memory=100, character_knowledge=100)
    deadline = time.monotonic()+45
    def counter():
        return OfficialTextCounter(config.get_volc_endpoint(),config.get_volc_model(),config.get_volc_api_key(),deadline=deadline)
    result = await freeze_chat_context(raw,counter(),deadline=deadline)
    independent = counter()
    expected_lines = [
        f'[2026-01-01 08:00:00] {role}："测试{word}{i}"'
        for i in (1,2,3) for role, word in (("用户","问题"),("林小梦","回答"))]
    variants = ["【最近对话】\n"+"\n".join(expected_lines[i:]) for i in (0,2,4)] + [""]
    history_counts = [*await independent.count_many(variants[:-1]),0]
    from backend.services.prompt_builder import MODULE_SEPARATOR
    full_counts = await independent.count_many(MODULE_SEPARATOR.join([
        raw.modules["system"],raw.modules["persona"],raw.modules["relationship"],raw.modules["time_activity"],
        *([text] if text else []),raw.modules["user_nickname"],PromptBuilder.render_user_input("合成输入")]) for text in variants)
    reserve = 200 + 2*await independent.count(MODULE_SEPARATOR)
    i = next(i for i in range(4) if history_counts[i] <= 90 and full_counts[i]+64+reserve <= 1600)
    assert i == 2 and result.history.message_ids == (5, 6)
    assert result.history.rendered_text == variants[i] and result.history.rendered_tokens == history_counts[i]
    assert result.fixed_prompt_tokens == full_counts[i]
    print("official counts",history_counts,"full",full_counts,"message_ids",result.history.message_ids)


@pytest.mark.asyncio
async def test_frozen_prompt_consumes_empty_routes_and_guard_without_history_changes():
    from datetime import timedelta
    from unittest.mock import AsyncMock
    from types import SimpleNamespace
    from backend.services.memory_prompt_builder import reserve_prompt
    from backend.services.memory_retrieval_pipeline import empty_retrieval_result
    from backend.services.prompt_builder import PromptBuilder
    raw = synthetic_context(memory=30,character_knowledge=30)
    counter = Counter()
    context = await freeze(raw,counter)
    skipped = empty_retrieval_result(raw.config,rewrite_deadline=45,original_deadline=180)
    assert skipped.queries.parsed is False and skipped.rewrite_state == "not_run"
    assert {q.question for q in skipped.queries.routes.values()} == {""}
    assert all(q.skipped and not q.keywords for q in skipped.queries.routes.values())
    assert skipped.retrieval_status == "skipped_by_router" and skipped.retrieval_deadline is None
    assert all(not r.candidates and not r.removed and not r.candidate_snapshots for r in skipped.routes.values())
    assert set(skipped.call_counts.values()) == {0}
    result = await PromptBuilder(None).build_memory_prompt(config=raw.config,retrieval=skipped,counter=counter,user_id=1,
        user_input=None,round_context=None,emotion_context=None,relationship_info=None,recent_conversations=None,
        prepared_context=context)
    assert result.modules["memory"] == result.modules["character_knowledge"] == ""
    guard = AsyncMock()
    guard.reserve.return_value=SimpleNamespace(selected=[],claim_id="claim")
    prepared = await reserve_prompt(result,config=raw.config,counter=counter,guard=guard,user_id=1,consumer_kind="main",
        execution_id="test",owner_id="owner",deadline_at=datetime.now(timezone.utc)+timedelta(seconds=180))
    assert guard.reserve.await_args.kwargs["candidates"] == []
    assert prepared.modules["recent_chat"] == context.history.rendered_text and prepared.prompt == result.prompt
    assert prepared.counter["total_charge"] <= raw.config.prompt["max_total"]


@pytest.mark.asyncio
async def test_real_selection_trims_only_memory_in_frozen_mode():
    from backend.services.memory_prompt_builder import build_prompt
    from tests.test_memory_prompt_selection import item, routes
    raw = synthetic_context(max_total=1024,memory=1000,character_knowledge=1000)
    modules = {**raw.modules,"recent_chat":"完整历史"*130}
    result = await build_prompt(config=raw.config,routes=routes(user=[item("user",n,"测试内容"*35) for n in range(1,8)]),
        modules=modules,counter=Counter(),user_id=12,frozen_history=True)
    assert result.modules["recent_chat"] == modules["recent_chat"]
    assert result.initial_selected and len(result.selected) < len(result.initial_selected)
    assert not result.over_budget


@pytest.mark.asyncio
async def test_fitted_title_without_optional_value_is_omitted():
    raw = synthetic_context(relationship=7,emotion=6,time_activity=6)
    raw = replace(raw,modules={**raw.modules,"relationship":"【关系状态】\n当前关系等级：陌生",
        "emotion":"【情绪状态】\n用户当前情绪：平静","time_activity":"【当前时间】\n现在是上午"})
    result = await freeze(raw,Counter())
    assert all(not result.modules[k] for k in ("relationship","emotion","time_activity"))
    assert not {"relationship","emotion","time_activity"}.intersection(result.visible_background)
