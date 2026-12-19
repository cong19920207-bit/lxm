"""M8: same transaction success boundary; no effect from failed turns."""
from datetime import datetime
import json

import pytest
from sqlalchemy import select

from backend.models import ChatGroupAttempt as Attempt, ChatVoiceMessage, ConversationLog as Log
from backend.models.chat_lifecycle import ChatGeneration, ChatGenerationMessage, ChatLifecycleEffect
from backend.services import chat_step6, chat_step6_window as window
from tests.test_chat_voice_admission import case, success, terminate, retry, eligibility
from tests.test_chat_voice_decision import submit, prepare, mysql

pytestmark = [pytest.mark.asyncio, mysql]


async def failed(case, body, reason="llm_failed", **kwargs):
    current = await submit(case, body, **kwargs)
    await terminate(case, current, reason)
    async with case[0]() as db:
        attempt = await db.get(Attempt, current.generation_id)
        effects = await db.scalar(select(ChatLifecycleEffect).where(ChatLifecycleEffect.owner_id == current.generation_id))
        assert not effects
        return attempt.trigger_message_id


async def completed(case, body=None, *, admission=None, **kwargs):
    handle, plan = await prepare(case, admission or await submit(case, body, **kwargs))
    async with case[0]() as db:
        pack = [await db.get(Log, item.id) for item in plan.turn.inputs]
        material = chat_step6.freeze(handle.generation_id, pack, plan)
    await success(case, handle)
    async with case[0]() as db:
        gen = await db.get(ChatGeneration, handle.generation_id)
        attempt = await db.get(Attempt, gen.generation_id)
        return gen.round_id, material, attempt.delivery["memory"]


async def recover(case, turn):
    async with case[0]() as db:
        return await window.restore(db, 1, turn[0], turn[1])


async def test_consecutive_failure_claimed_once_before_background_extraction(case):
    a = await failed(case, "我下周三去上海面试，记得鼓励我", voice=True, when=datetime(2026, 12, 14))
    b = await failed(case, "我养了一只猫")
    c = await completed(case, "你吃饭了吗")
    d = await completed(case, "面试改到周四")
    assert d[2]["boundary"]["generation"] == c[1].generation_id
    assert d[2]["boundary"]["id"] and not d[2]["selected"]
    assert not (await recover(case, d)).previous
    saved = await recover(case, c)
    assert [i.message_id for i in saved.previous] == [a,b]
    assert [i.body for i in saved.current] == ["你吃饭了吗"]
    data = json.loads(saved.render(["吃过啦"]))
    assert data["旧失败用户事实候选"][0]["原受理日期"] == "2026-12-14"
    assert "面试" not in str(c[2]) and "面试" not in str(data["当前有效组"])
    async with case[0].begin() as db:
        row = await db.get(Log, b)
        row.content = "[消息已删除]"
    assert [i.message_id for i in (await recover(case,c)).previous] == [a]


async def test_ten_positions_not_ten_candidates_and_no_age_cutoff(case):
    outside = await failed(case, "我住在南京")
    first = await failed(case, "我住在北京", when=datetime(2026, 12, 10))
    command = await failed(case, "提醒我周五交作业，叫我老板")
    blocked = await failed(case, "我不能提供这个", "content_blocked")
    unverified = await failed(case, "我在上学", channel="open")
    skipped = await failed(case, "我常去图书馆")
    missing = await failed(case, "我最爱蓝色")
    revoked = await failed(case, "我喜欢这本书", voice=True)
    repeated = await failed(case, "我喜欢喝红茶")
    last = await failed(case, "我最近学游泳")
    async with case[0].begin() as db:
        member = await db.scalar(select(ChatGenerationMessage).where(ChatGenerationMessage.conversation_id == skipped))
        member.in_prompt = False
        (await db.get(Log, missing)).content = ""
        media = await db.scalar(select(ChatVoiceMessage).where(ChatVoiceMessage.conversation_id == revoked))
        media.availability, media.cleanup_status = "revoked", "pending"
    turn = await completed(case, "下午好")
    saved = turn[2]
    assert saved["window"] == [first,command,blocked,unverified,skipped,missing,revoked,repeated,last,
                               turn[1].current[0].message_id]
    assert outside not in saved["window"]
    assert [i.message_id for i in (await recover(case,turn)).previous] == [first,repeated,last]
    assert {r["id"]:r["reason"] for r in saved["excluded"]} == {
        command:"no_statement", blocked:"unsafe", unverified:"not_author", skipped:"outside_prompt",
        missing:"removed", revoked:"revoked", turn[1].current[0].message_id:"current"}


async def test_retry_stays_current_and_closed_success_never_reappears(case):
    a = await failed(case, "我喜欢奶茶")
    rid = await failed(case, "我下周去旅行", voice=True)
    current = await retry(case, "retry-voice", await eligibility(case))
    turn = await completed(case, admission=current)
    material = await recover(case, turn)
    assert [i.message_id for i in material.previous] == [a]
    assert [i.message_id for i in material.current] == [rid]
    after = await failed(case, "我在学画画")
    latest = await completed(case, "那好吧")
    assert [i.message_id for i in (await recover(case, latest)).previous] == [after]
    assert {a,rid} <= {r["id"] for r in latest[2]["excluded"] if r["reason"] == "prior_success"}
