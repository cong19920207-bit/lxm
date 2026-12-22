"""Ordinary chat Step6. Real prompt assembly and source checks, no model calls."""
from datetime import datetime
import json
from types import SimpleNamespace as NS

import pytest

from backend.services import chat_step6 as chat, chat_step6_facts as facts, memory_llm_service as memory

DAY = datetime(2026, 12, 22, 4)
DOG = "生活-宠物-小狗："
BALL = "爱好-球类-羽毛球："
FOOD = "饮食-水果-草莓："


def message(body, number=1):
    return chat.Input(number, number, DAY, "g", body)


def screen(source, *candidates, history=()):
    material = chat.Material("g", (message(source),), antecedents=history)
    return facts.screen(28, material, memory.Step6MemoryOutput(UserSettings="\n".join(candidates)))


async def prompt(body, *, guidance=None, previous=()):
    material = chat.Material("g", (message(body),), previous=previous, guidance=guidance or {})
    return await memory.build_step6_prompt(
        persona_text="测试", level_name="朋友", relation_description=None, user_real_name=None,
        user_hobby_name=None, user_description=None, character_purpose=None, character_attitude=None,
        recent_conversations=[NS(role="user", content="我喜欢无糖豆浆。"), NS(role="assistant", content="以前的回复")],
        step5_messages=[NS(content="本轮回复")], user_input="未入包", chat_material=material)


@pytest.mark.asyncio
@pytest.mark.parametrize("body", ["我喜欢打羽毛球。", "我养了一只小狗，小梦，用语音回我吧。", "家里养了一只小狗。"])
async def test_independent_facts_do_not_prompt_for_historical_facts(body):
    value = await prompt(body, guidance={"guide": "增补规则"})
    assert body in value and "本轮回复" in value and "增补规则" in value
    assert "无糖豆浆" not in value and "以前的回复" not in value and "未入包" not in value
    assert "请合并新旧 value" not in value


@pytest.mark.asyncio
@pytest.mark.parametrize("body", ["是周四，不是周三。", "我喜欢那个。", "我也喜欢吃草莓。", "是的，还是原计划。"])
async def test_keeps_reference_context_for_corrections_and_ambiguous_inputs(body):
    assert "以前的回复" in await prompt(body)


@pytest.mark.asyncio
async def test_eligible_failed_inputs_remain_separate_and_example_survives_validator():
    value = await prompt("我喜欢打羽毛球。", previous=(message("我养了一只小狗。", 0),))
    assert "旧失败用户事实候选" in value and "我养了一只小狗。" in value
    example = json.loads(chat.defaults()["few_shot_example"])
    assert set(example) == set(memory.Step6MemoryOutput.model_fields)
    result, proofs, bad = screen("我养了两只兔子。我喜欢练书法。这次请回文字。", example["UserSettings"])
    assert len(proofs) == 2 and not bad
    assert {v.value for v in proofs.values()} == {"用户养了两只兔子", "用户喜欢练书法"}
    assert "回文字" not in result.UserSettings


@pytest.mark.parametrize("source,candidate,stored", [
    ("我养了一只小狗，小梦，用语音回我吧。", DOG+"用户饲养了一只小狗", DOG+"用户养了一只小狗"),
    ("我养了一只小狗。", DOG+"用户有一只小狗", DOG+"用户养了一只小狗"),
    ("家里养了一只小狗。", DOG+"用户家里养了一只小狗", DOG+"用户家里养了一只小狗"),
    ("我喜欢打羽毛球。", BALL+"用户喜欢羽毛球", BALL+"用户喜欢打羽毛球"),
    ("我明天去杭州参展。", "出行-参展-杭州：用户计划于2026年12月23日前往杭州参展",
     "出行-参展-杭州：用户计划于2026年12月23日前往杭州参展"),
])
def test_bounded_equivalences_keep_source_detail_and_proof(source, candidate, stored):
    result, proofs, bad = screen(source, candidate)
    assert result.UserSettings == stored and not bad
    proof, = proofs.values()
    assert proof.value == stored.split("：")[1] and proof.audit()["sources"] == [1] and proof.independent


@pytest.mark.parametrize("body", ["我喜欢打羽毛球和吃草莓。", "我喜欢打羽毛球，也喜欢吃草莓。"])
def test_coordinated_preferences_preserve_their_own_verbs(body):
    lines = [BALL+"用户喜欢打羽毛球", FOOD+"用户喜欢吃草莓"]
    result, proofs, bad = screen(body, *lines)
    assert result.UserSettings.splitlines() == lines and not bad and len(proofs) == 2
    assert all(p.independent for p in proofs.values())


@pytest.mark.parametrize("source,value", [
    ("我不喜欢打羽毛球。", "用户喜欢羽毛球"),
    ("我喜欢看羽毛球。", "用户喜欢打羽毛球"),
    ("我喜欢羽毛球。", "用户喜欢打羽毛球"),
    ("我不喜欢打羽毛球和吃草莓。", "用户喜欢吃草莓"),
    ("我喜欢打羽毛球和吃草莓吗？", "用户喜欢打羽毛球"),
    ("我喜欢打羽毛球和吃草莓的朋友。", "用户喜欢打羽毛球"),
    ("如果我喜欢打羽毛球和吃草莓。", "用户喜欢吃草莓"),
    ("我喜欢打羽毛球和吃草莓。", "用户喜欢吃羽毛球"),
    ("家里养了一只小狗。", "用户养了一只小狗"),
    ("朋友家里养了一只小狗。", "用户家里养了一只小狗"),
    ("我没有养一只小狗。", "用户有一只小狗"),
    ("我养了两只小狗。", "用户饲养了一只小狗"),
    ("我养过一只小狗。", "用户有一只小狗"),
    ("我想养一只小狗。", "用户有一只小狗"),
    ("我朋友说，家里养了一只小狗。", "用户家里养了一只小狗"),
    ("请念「我养了一只小狗」。", "用户饲养了一只小狗"),
    ("我养了一只小狗。", "用户养了一只小猫"),
    ("你记得我喜欢什么运动吗？", "用户喜欢打羽毛球"),
    ("我明天去杭州参展。", "用户计划于2026年12月23日前往北京参展"),
])
def test_does_not_expand_uncertain_or_different_facts(source, value):
    result, proofs, bad = screen(source, DOG+value, history=(message("我喜欢打羽毛球。", 0),))
    assert result.UserSettings == "无" and not proofs and bad[0]["reason"] == "unproven"


def test_rephrasing_cannot_resurrect_retracted_preference_or_duplicate_an_exact_one():
    assert not screen("我喜欢打羽毛球。我不喜欢打羽毛球了。", BALL+"用户喜欢羽毛球")[1]
    assert not screen("我喜欢打羽毛球。我不喜欢羽毛球了。", BALL+"用户喜欢羽毛球")[1]
    result, proofs, bad = screen("我养了一只小狗。", DOG+"用户饲养了一只小狗", "宠物-动物-狗：用户养了一只小狗")
    assert len(proofs) == 1 and bad[0]["reason"] == "duplicate"
    assert result.UserSettings == DOG+"用户养了一只小狗"


def test_abbreviated_activity_requires_a_unique_match():
    assert not screen("我喜欢打皮球。我喜欢踢皮球。", BALL+"用户喜欢皮球")[1]


def test_history_only_can_never_supply_an_alias():
    result, proofs, bad = screen("你还记得我养了什么？", DOG+"用户有一只小狗",
                                 history=(message("我养了一只小狗。", 0),))
    assert result.UserSettings == "无" and not proofs and bad[0]["reason"] == "unproven"
