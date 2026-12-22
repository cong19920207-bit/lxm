"""N38, N61, N62. SQL intent checks and real writer with a local vector transport."""
from datetime import datetime
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from backend.models import ChatGroupAttempt, ConversationLog, Relationship
from backend.models.memory_control import MemoryRuntimeFence
from backend.services import chat_step6_facts as facts, step6_orchestrator as runner
from backend.services.chat_step6 import Material, Input
from backend.services.memory_business_writer import MemoryBusinessWriter
from backend.services.memory_llm_service import Step6MemoryOutput as Output
from backend.services.memory_mutation_service import MemoryMutationService
from tests.chat_voice_memory_support import LocalIndex, TARGET, ENVIRONMENT
from tests.test_chat_voice_window import case, completed, failed, mysql, recover

PLAN = "工作-求职-面试计划："
CAT = "生活-宠物-养猫："
TEA = "饮食-饮品-偏好："
DAY = datetime(2026,12,18,2)


def check(old, current, *lines):
    material = Material("g", (Input(2,2,DAY,"g",current),), (Input(1,1,DAY,"a",old),))
    return facts.screen(1,material,Output(UserSettings="\n".join(lines), CharacterPurpose="提醒他",
        UserHobbyName="老板", CharacterPrivateSettings=CAT+"已经提醒", RelationDescription="关系变好"))


def test_date_resolved_at_first_acceptance_and_single_joint_correction():
    old = "我下周三去上海面试，记得鼓励我"
    original = PLAN + "用户计划于2026年12月23日在上海面试"
    edited = PLAN + "用户计划于2026年12月24日在上海面试"
    output, proofs, skipped = check(old, "吃过了吗", original, edited)
    assert output.UserSettings == original and len(skipped)==1
    assert next(iter(proofs.values())).origin == "previous"
    assert output.CharacterPurpose == output.CharacterPrivateSettings == output.UserHobbyName == "无"
    for phrase in ("改到周四了", "面试改成周四了", "是周四，不是周三"):
        output, proofs, skipped = check(old, phrase, original, edited)
        assert output.UserSettings == edited
        assert next(iter(proofs.values())).origin == "both"
        assert len(skipped)==1
    assert check(old, "取消了", original)[0].UserSettings == "无"


def test_negative_correction_excludes_old_value_without_hiding_unrelated_facts():
    result, proofs, skipped = check("我喜欢花茶，也养了一只猫", "我不喜欢花茶了",
        TEA+"用户喜欢花茶", CAT+"用户养了一只猫", TEA+"用户不喜欢花茶了")
    assert result.UserSettings.splitlines() == [CAT+"用户养了一只猫", TEA+"用户不喜欢花茶了"]
    assert len(proofs)==2 and [s["reason"] for s in skipped]==["unproven"]
    assert check("我喜欢花茶", "我不喜欢花茶了", TEA+"用户喜欢花茶")[0].UserSettings == "无"
    assert check("我喜欢花茶", "我不喜欢咖啡", TEA+"用户喜欢花茶")[0].UserSettings == TEA+"用户喜欢花茶"


@pytest.mark.parametrize("old,bad",[
    ("我不喜欢茉莉茶", "用户喜欢茉莉茶"),
    ("我没有养猫", "用户养猫"),
    ("我下周三去上海面试", "用户已于2026年12月23日在上海面试"),
    ("我下周三去上海面试", "用户计划于2026年12月24日在上海面试"),
    ("我下周三去上海面试", "用户计划于2026年12月23日在北京面试"),
    ("如果我下周去上海面试", "用户下周去上海面试"),
    ("我朋友说「我爱喝茶」", "用户爱喝茶"),
    ("记得鼓励我，叫我老板", "用户叫老板"),
    ("我养了一只猫", "用户养了一只猫且住在江边"),
    ("我可能叫小王", "用户叫小王"),
    ("我叫小王，没听清", "用户叫小李"),
])
def test_no_partial_overlapping_or_unsupported_match(old,bad):
    direct = TEA+"用户喜欢花茶"
    result, proofs, refused = check(old, "我喜欢花茶", PLAN+bad, direct)
    assert result.UserSettings == direct
    assert len(proofs) == len(refused) == 1
    assert refused[0]["reason"] == "unproven"


async def runtime(case, monkeypatch):
    sessions = case[0]
    async with sessions.begin() as db:
        db.add(MemoryRuntimeFence(environment_id=ENVIRONMENT, target_epoch=1, target_fingerprint=TARGET, mode="active"))
        db.add(Relationship(user_id=1,level=1,growth_value=10, future_timestamp=1900000000, future_action="保留旧预约"))
    remote = LocalIndex()
    mutation = MemoryMutationService(sessions, remote, ENVIRONMENT, "test", allow_isolated=True)
    writer = MemoryBusinessWriter(sessions, mutation,
        NS(target_epoch=1,target_fingerprint=TARGET.hex(),encoder_version="test",config_snapshot_id="local"),
        AsyncMock(return_value=[1.]+[0.]*1023))
    monkeypatch.setattr(runner,"async_session_maker",sessions)
    return writer,remote


def snapshot(turn):
    return runner.Step6Snapshot(1,turn[0],[NS(content="吃过啦")],"本轮", "人格","朋友", chat_material=turn[1])


async def run(monkeypatch, writer, snap, *lines, during=None):
    async def model(prompt, **kwargs):
        assert snap.chat_material.render(["吃过啦"]) in prompt
        if during:
            await during()
        return Output(UserSettings="\n".join(lines),UserHobbyName="老板" if snap.chat_material.previous else "无",
                      RelationDescription="已获鼓励" if snap.chat_material.previous else "无").model_dump_json()
    mock = AsyncMock(side_effect=model)
    monkeypatch.setattr(runner.llm_client, "chat_sync", mock)
    report = await runner._step6_pipeline(snap, writer=writer)
    assert mock.await_count == 1
    return report


async def audit(case, turn):
    async with case[0]() as db:
        row = await db.get(ChatGroupAttempt, turn[1].generation_id)
        return row.delivery["memory"]


@mysql
@pytest.mark.asyncio
@pytest.mark.parametrize("voice", [False, True])
async def test_rephrased_fact_keeps_bound_user_source_and_no_history_copy(case, monkeypatch, voice):
    writer, remote = await runtime(case, monkeypatch)
    await completed(case, "我喜欢喝花茶。")
    turn = await completed(case, "我养了一只小狗。", voice=voice)
    report = await run(monkeypatch, writer, snapshot(turn),
                       "生活-宠物-小狗：用户饲养了一只小狗", TEA+"用户喜欢喝花茶")
    assert report["counts"]["user"] == len(remote.calls) == 1
    assert remote.calls[0]["fields"]["content"] == "生活-宠物-小狗：用户养了一只小狗"
    records = (await audit(case, turn))["facts"]
    success, = [r for r in records if r.get("result") == "confirmed"]
    assert success["origin"] == "current" and success["sources"] == [turn[1].current[0].message_id]
    assert [r["reason"] for r in records if r.get("reason")] == ["unproven"]


@mysql
@pytest.mark.asyncio
@pytest.mark.parametrize("body,action,when",[
    ("请用语音原样读我上一轮说的那句。","无","无"),
    ("请用语音原样读我上一轮说的那句。","两小时别发语音","明天上午十点"),
    ("请用两条语音分别说「早安」和「晚安」，明天上午十点去图书馆的行程用文字发我。","去图书馆","明天上午十点"),
    ("用声音说早安和晚安，明天上午十点去图书馆的行程用文字发我。","无","无"),
])
async def test_reading_and_formatting_do_not_create_or_clear_an_appointment(case,monkeypatch,body,action,when):
    from sqlalchemy import select
    writer, remote = await runtime(case,monkeypatch)
    turn = await completed(case,body)
    snap = snapshot(turn)
    snap.future_action, snap.future_time_natural = action, when
    await run(monkeypatch,writer,snap,"沟通-偏好-语音：用户两小时别发语音")
    assert not remote.calls
    async with case[0]() as db:
        rel = await db.scalar(select(Relationship).where(Relationship.user_id==1))
        assert (rel.future_timestamp,rel.future_action)==(1900000000,"保留旧预约")


def test_read_aloud_does_not_accept_role_or_user_facts_from_the_previous_turn():
    command = Input(2,2,DAY,"g","请用语音原样读我上一轮说的那句。")
    output, proofs, _ = facts.screen(1,Material("g",(command,)),Output(
        UserSettings="沟通-偏好-语音：用户两小时别发语音",CharacterPurpose="不再发语音",
        CharacterPrivateSettings=CAT+"已经提醒",RelationDescription="关系变好"))
    assert not proofs
    assert output.UserSettings==output.CharacterPurpose==output.CharacterPrivateSettings==output.RelationDescription=="无"


@pytest.mark.parametrize("request_body,read_only",[
    ("请用语音读「明天提醒我办卡」，再发文字说明。",True),
    ("请用语音读「明天提醒我办卡」。",True),
    ("把我上一轮说的那句读一遍。再帮我取消明天的提醒。",False),
    ("用语音说早安，行程发文字。另外明早八点提醒我带伞。",False),
    ("明天八点提醒我带伞。",False),("今天降温了。",False)])
def test_unquoted_scheduling_requests_keep_the_normal_path(request_body,read_only):
    assert facts.delivery_only(Material("g",(Input(1,1,DAY,"g",request_body),))) is read_only


@mysql
@pytest.mark.asyncio
async def test_dedupe_sources_one_model_one_relationship_no_old_side_effects(case,monkeypatch):
    writer, remote = await runtime(case,monkeypatch)
    a = await failed(case, "我养了一只猫，我喜欢红茶，叫我老板，记得鼓励我")
    turn = await completed(case,"我住在南京，我喜欢红茶")
    snap = snapshot(turn)
    lines = [TEA+"用户喜欢红茶",CAT+"用户养了一只猫","生活-居住-城市：用户住在南京",TEA+"用户喜欢红茶"]
    report = await run(monkeypatch,writer,snap,*lines)
    assert report["counts"]["user"] == len(remote.calls) == 3, report
    data = await audit(case,turn)
    assert {r["origin"] for r in data["facts"]} == {"previous","both","current"}
    assert next(r["sources"] for r in data["facts"] if r["origin"]=="previous") == [a]
    assert len([r for r in data["facts"] if r.get("receipt")]) == 3
    assert any(r["reason"]=="duplicate" for r in data["facts"])
    assert all(t not in str(data) for t in ("老板","红茶","南京","养猫"))
    async with case[0]() as db:
        from sqlalchemy import select
        rel = await db.scalar(select(Relationship).where(Relationship.user_id==1))
        assert rel.user_hobby_name is None and rel.relation_description is None
        assert rel.future_action == "保留旧预约"
    await runner._step6_pipeline(snap,writer=writer)
    assert runner.llm_client.chat_sync.await_count == 1
    assert len(remote.calls) == 3 and (await audit(case,turn))["relationship_skipped"]


@mysql
@pytest.mark.asyncio
async def test_cleanup_during_extraction_preserves_other_current_fact(case,monkeypatch):
    writer, remote = await runtime(case,monkeypatch)
    a = await failed(case, "我养了一只猫，我下周三去上海面试")
    turn = await completed(case,"我喜欢花茶")
    async def remove():
        async with case[0].begin() as db:
            (await db.get(ConversationLog,a)).content="[消息已删除]"
    report = await run(monkeypatch,writer,snapshot(turn), CAT+"用户养了一只猫",
        PLAN+"用户养了一只猫且喜欢花茶", TEA+"用户喜欢花茶", during=remove)
    assert report["counts"]["user"] == len(remote.calls) == 1, report
    assert remote.calls[0]["fields"]["content"] == TEA+"用户喜欢花茶"
    reasons = {r.get("reason") for r in (await audit(case,turn))["facts"]}
    assert {"chat_source_removed","unproven"} <= reasons


@mysql
@pytest.mark.asyncio
@pytest.mark.parametrize("previous",[False,True])
async def test_late_success_and_late_candidate_cannot_overwrite_newer(case,monkeypatch,previous):
    writer, remote = await runtime(case,monkeypatch)
    body = "我下周四去上海面试"
    if previous:
        a = await failed(case,body,voice=True)
        older = await completed(case,"吃过了吗")
    else:
        older = await completed(case,body,voice=True)
        a = older[1].current[0].message_id
    newer = await completed(case,"我下周三去上海面试，不是周四",voice=not previous)
    first = await run(monkeypatch,writer,snapshot(newer),PLAN+"用户计划于2026年12月23日在上海面试")
    assert first["counts"]["user"] == 1, first
    second = await run(monkeypatch,writer,snapshot(older),PLAN+"用户计划于2026年12月24日在上海面试")
    assert second["counts"]["user"] == 0 and len(remote.calls)==1
    assert "23日" in remote.calls[0]["fields"]["content"]
    assert (await audit(case,older))["facts"][0]["reason"] == "chat_newer_value"
    assert (await audit(case,older))["relationship_skipped"]
    async with case[0]() as db:
        assert (await db.get(ConversationLog,a)).content == body

@mysql
@pytest.mark.asyncio
async def test_correction_uses_completed_reference_without_reextracting_history(case,monkeypatch):
    from dataclasses import replace
    writer, remote = await runtime(case,monkeypatch)
    first = await completed(case, "我下周四去上海面试，也刚养了一只猫", voice=True)
    item, = first[1].current
    turn = await completed(case, "是周三，不是周四")
    snap = snapshot(turn)
    snap.chat_material = replace(turn[1],antecedents=(replace(item,group_id=first[0]),))
    edited = PLAN+"用户计划于2026年12月23日在上海面试"
    result = await run(monkeypatch,writer,snap,edited,CAT+"用户养了一只猫")
    assert not snap.chat_material.previous
    assert result["counts"]["user"] == len(remote.calls) == 1, result
    assert remote.calls[0]["fields"]["content"] == edited
    adopted = next(i for i in (await audit(case,turn))["facts"] if i.get("receipt"))
    assert adopted["origin"] == "current" and adopted["sources"] == [item.message_id,turn[1].current[0].message_id]


@mysql
@pytest.mark.asyncio
async def test_delayed_preference_cannot_override_later_negative_statement(case,monkeypatch):
    writer, remote = await runtime(case,monkeypatch)
    earlier = await completed(case,"我喜欢花茶")
    await completed(case,"我不喜欢花茶了",voice=True)
    result = await run(monkeypatch,writer,snapshot(earlier),TEA+"用户喜欢花茶")
    assert result["counts"]["user"] == 0 and not remote.calls
    assert (await audit(case,earlier))["facts"][0]["reason"] == "chat_later_correction"


@mysql
@pytest.mark.asyncio
async def test_independent_current_support_survives_retraction_of_old_copy(case,monkeypatch):
    writer, remote = await runtime(case,monkeypatch)
    a = await failed(case,"我下周四去上海面试，也刚养了一只猫")
    turn = await completed(case,"我养了一只猫")
    async def clear():
        async with case[0].begin() as db:
            (await db.get(ConversationLog,a)).content = ""
    result = await run(monkeypatch,writer,snapshot(turn), CAT+"用户养了一只猫",during=clear)
    assert result["counts"]["user"] == len(remote.calls) == 1
    assert (await audit(case,turn))["facts"][0]["origin"] == "both"
