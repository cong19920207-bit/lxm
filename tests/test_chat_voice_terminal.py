"""持久化终态原因、跨入口一致性及原组资格。"""
from dataclasses import replace
import json
from uuid import uuid4

import pytest
from sqlalchemy import select,func

from backend.models import ChatGroupAttempt, ConversationLog
from backend.models.chat_lifecycle import ChatGeneration,ChatLifecycleEffect,ChatResendQuota
from backend.routers.chat import _sse_chat_wait_bundle
from backend.services import chat_lifecycle as life, open_chat_service as v1
from backend.services.chat_voice_decision import authorize
from backend.services.chat_voice_reply import inspect_reply
from backend.services.chat_voice_terminal import INCOMPLETE
from tests.test_chat_voice_admission import case,eligibility,retry,running,terminate
from tests.test_chat_voice_decision import submit,prepare,mysql,settle,state,at
from tests.test_chat_voice_reply import response

pytestmark = [pytest.mark.asyncio,mysql]


async def read(case,ad):
    async with case[0]() as db:
        return await life.read_status(db,1,"send",ad.request_id,h5=True)


@pytest.mark.parametrize("case_name,expected,prompt,allowed",[
    ("voice_only","not_selected","这次没能发出语音",True),
    ("conflict","conflict","这些要求没法同时满足，请重新说明",False),
    ("unknown","intent_unknown","这次没能确认你的回复要求",True),
    ("missing","source_missing","请重新说明希望我怎么回复",False),
    ("quote","history_unresolved","请重新发一下要逐字朗读的原句",False),
    ("malformed","model_invalid","这次回复没能生成",True),
    ("blocked","content_blocked","消息包含不适当内容，请修改后重试",False)])
async def test_recoverable_status_only_cross_surface(case,case_name,expected,prompt,allowed):
    body={"voice_only":"只发语音","conflict":"只发语音且必须提供可点击链接",
          "quote":"把我上一轮那句话原样读一遍"}.get(case_name,"你好")
    ad = await submit(case,body)
    handle,ctx=await prepare(case,ad)
    raw=response("未交付的原稿",reply_mode="text",voice_request="unknown")
    d=await authorize(case[0],handle,ctx,inspect_reply("broken" if case_name=="malformed" else raw),
                      safe=case_name not in ("blocked","malformed"))
    assert d.permission.route in ("failed","status")
    # 关键原文缺失与普通模型缺字段的区别来自服务端，均可复用 llm_failed。
    detail = "source_missing" if case_name=="missing" else d.permission.reason
    assert await life.fail(handle,"content_blocked" if case_name=="blocked" else "llm_failed",detail=detail)
    status=await read(case,ad)
    assert status["processing_state"]=="failed" and not status["pending_message_ids"]
    assert status["status_reason"]==("content_blocked" if case_name=="blocked" else "llm_failed")
    eligible=await eligibility(case)
    async with case[0]() as db:
        key=("conversation",ctx.turn.inputs[0].id)
        history=(await life.project_chat_message_states(1,[key],db))[key]
        assert await db.scalar(select(func.count()).select_from(ChatLifecycleEffect))==0
        assert await db.scalar(select(func.count()).select_from(ConversationLog))==1
        repeated=await life.duplicate(db,1,"send",ad.request_id,body)
        assert repeated.repeated and repeated.generation_id==ad.generation_id
    events=[json.loads(v[6:]) async for v in _sse_chat_wait_bundle(1,ad.generation_id,ad)]
    assert [ev["type"] for ev in events]==["meta","failed"] and events[0]["message_count"]==0
    assert "未交付的原稿" not in str(events)
    for saved in (status,eligible,history,events[-1],await read(case,ad)):
        assert saved["failure_reason"]==expected and saved["failure_message"]==prompt
        assert saved["can_resend"]==allowed
    if case_name=="voice_only":
        async with case[0]() as db:
            result=await v1.open_resend(1,db,None,str(uuid4()))
            assert result.code==10107 and "支持语音消息" in result.message
        async with case[0]() as db:
            assert await db.scalar(select(func.count()).select_from(ChatGeneration))==1
            assert await db.scalar(select(func.count()).select_from(ChatResendQuota))==0
    if allowed:
        repeated=await retry(case,"retry",eligible)
        assert repeated.generation_id!=ad.generation_id
    else:
        with pytest.raises(life.AdmissionError) as error:
            await retry(case,"retry",None)
        assert error.value.code==10107


async def test_listening_before_after_main_model_and_failed_restore(case):
    ad=await submit(case,"两小时别发语音")
    await terminate(case,ad,"deadline_exceeded")
    assert (await read(case,ad))["failure_note"]==INCOMPLETE
    assert not (await state(case,at(10,1))).restricted
    again=await retry(case,"same",await eligibility(case))
    h,d=await settle(case,again,at(10,5),time_index=0,time_kind="duration",time_span=[0,3])
    assert d.listening["outcome"]=="applied"
    await life.fail(h,"llm_failed")
    assert "failure_note" not in (await read(case,ad))
    new=await submit(case,"已经能听语音了",15)
    h,d=await settle(case,new,at(10,15),action="restore",span=[0,80])
    assert d.listening["outcome"]=="unconfirmed"
    await life.fail(h,"llm_failed")
    for _ in range(2):
        failure=await read(case,new)
        assert failure["failure_note"]==INCOMPLETE and "listening_notice" not in failure
        assert (await state(case,at(10,16))).expires_at==at(12)
    assert not (await read(case,ad))["can_resend"]


async def test_unknown_commit_and_execution_lost_not_eligible(case):
    ad=await submit(case,"只有一次")
    h=await running(case,ad)
    await life.prepare_commit(h,str(uuid4()))
    result=await read(case,ad)
    assert result["processing_state"]=="unverified" and not result["can_resend"]
    assert "failure_message" not in result and not await life.fail(h,"llm_failed")
    assert await life.reconcile(1,ad.generation_id)=="failed"
    new=await submit(case,"换一个问题")
    await terminate(case,new,"execution_lost")
    assert not (await eligibility(case))["can_resend"]
