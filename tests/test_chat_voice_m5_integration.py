"""普通聊天真实主入口到 SQL 交付，替代模型、语音服务和记忆写入。"""
import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from backend.models import ChatGroupAttempt
from backend.models.chat_lifecycle import ChatLifecycleEffect
from backend.routers import chat
from backend.services import chat_memory_pipeline as pipe,chat_voice_processing as proc,chat_voice_synthesis as synth
from backend.services.chat_voice_reply import inspect_reply
from tests.test_chat_voice_arrangement import SOURCES,LINK,controls,packed,voice,text
from tests.test_chat_voice_decision import submit,prepare,mysql
from tests.test_chat_voice_admission import case
from tests.test_chat_voice_synthesis import cap,published,credentials,Provider
from tests.test_chat_voice_delivery import check
from tests.test_chat_voice_reply import response

pytestmark = [pytest.mark.asyncio,mysql]


async def test_ordinary_generation_commits_happy_speech_once_and_gives_step6_original(case,controls,cap,monkeypatch):
    h,ctx = await prepare(case,await submit(case,"我面试过了"))
    ctx=replace(ctx,turn=replace(ctx.turn,capability=cap))
    raw=SimpleNamespace(round_context={"level_name":"朋友"},persona=SimpleNamespace(text="测试"))
    monkeypatch.setattr(pipe,"read_main_context",AsyncMock(return_value=raw))
    monkeypatch.setattr(pipe,"build_main_prompt",AsyncMock(return_value=(SimpleNamespace(voice_plan=ctx),)))
    monkeypatch.setattr(pipe,"check_chat_owner",AsyncMock())
    main=AsyncMock(return_value=inspect_reply(response(*SOURCES,voice_request="auto")))
    monkeypatch.setattr(pipe,"call_main_model",main)
    monkeypatch.setattr(chat,"check_content",AsyncMock(return_value={"is_safe":True}))
    writer,post = AsyncMock(return_value={"counts": {}, "items": []}),AsyncMock()
    monkeypatch.setattr(chat,"execute_step6",writer)
    monkeypatch.setattr(chat,"_post_bundle_success_tasks",post)
    p=Provider(1900)
    monkeypatch.setattr(synth,"ChatTTS",lambda:p)
    monkeypatch.setattr(synth,"current_capability",AsyncMock(return_value=cap))
    bodies=("真的过了呀？太好啦！","明天上午十点前记得确认入职。",LINK)
    polish=packed(voice(bodies[0],"happy"),text(bodies[1]),text(LINK))
    sent=[]
    def transport(req):
        sent.append(req)
        return httpx.Response(200,json={"choices":[{"message":{"content":polish}}]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        monkeypatch.setattr(proc.llm_client,"_client",http)
        await chat._run_owned_bundle(h)
    for _ in range(100):
        async with case[0]() as db:
            effects=list(await db.scalars(select(ChatLifecycleEffect.state)))
        if effects==["done","done"]:
            break
        await asyncio.sleep(.02)
    assert effects==["done","done"]
    main.assert_awaited_once()
    writer.assert_awaited_once()
    post.assert_awaited_once()
    assert len(sent)==len(p.calls)==1
    assert p.calls[0][2:4]==(bodies[0],"happy")
    assert tuple(m.content for m in writer.await_args.args[0].step6_messages)==SOURCES
    expected=SimpleNamespace(handle=h,arrangement=SimpleNamespace(items=[SimpleNamespace(content=s) for s in bodies]))
    await check(case,expected,["voice","text","text"])
    snap = writer.await_args.args[0]
    assert snap.chat_material.generation_id == h.generation_id
    assert [m.body for m in snap.chat_material.current] == [snap.user_input] == ["我面试过了"]
    assert bodies[0] not in snap.chat_material.render(list(SOURCES))
    from backend.services.chat_completed_history import read_completed_history
    async with case[0]() as db:
        attempt = await db.get(ChatGroupAttempt, h.generation_id)
        history = await read_completed_history(db, 1)
    assert attempt.delivery["input"]["members"][0]["id"] == snap.chat_material.current[0].message_id
    assert [m.content for m in history.rounds[-1].messages if m.role=="assistant"] == list(bodies)
    controls.assert_not_awaited()
