"""M7 N34：两个独立 H5 会话通过本地进程管道访问同一组 ASGI 路由及隔离 MySQL。"""
import asyncio
import json
import os
from pathlib import Path

import pytest
from sqlalchemy import select

from backend.models import ChatGroupAttempt, ConversationLog
from backend.models.chat_lifecycle import ChatResendQuota
from backend.models.visitor import VisitorChatFact
from backend.services import chat_service
from tests.test_chat_voice_admission import case, send, terminate, eligibility
from tests.test_chat_voice_decision import mysql

NODE = os.getenv("CHAT_VOICE_BROWSER_NODE")
pytestmark = [pytest.mark.asyncio, mysql, pytest.mark.skipif(not NODE, reason="requires local Node, Playwright and Chrome")]


@pytest.mark.parametrize("sender", ["shell", "standalone"])
async def test_two_pages_retry_only_the_original_failed_group(case, monkeypatch, sender):
    sessions, _, client = case
    # 实际 H5 会随发送请求提交访客统计引用。仅此临时数据库需要访客事实表。
    async with sessions.begin() as db:
        await (await db.connection()).run_sync(VisitorChatFact.__table__.create, checkfirst=True)
    first = await send(case, "original", content="第一组的请求")
    await terminate(case, first)
    initial = await eligibility(case)
    submit = chat_service.submit

    async def fail_model(*args, **kwargs):
        admission = await submit(*args, **kwargs)
        if not admission.repeated:
            await terminate(case, admission)
        return admission

    monkeypatch.setattr(chat_service, "submit", fail_model)
    child = await asyncio.create_subprocess_exec(
        NODE, str(Path(__file__).with_name("chat_voice_clients.cjs")), sender,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    attempts = []
    try:
        async with asyncio.timeout(75):
            while line := await child.stdout.readline():
                req = json.loads(line)
                url = req["url"]
                assert url.startswith("/api/chat/")
                reply = await client.request(req["method"], url, content=req["body"],
                                             headers={"content-type": "application/json"})
                assert reply.status_code == 200
                if url == "/api/chat/resend":
                    attempts.append(json.loads(req["body"]))
                    assert req["idempotencyKey"] == attempts[-1]["client_resend_id"]
                    if len(attempts) == 1:
                        assert reply.json()["code"] == 10107
                        assert attempts[0]["group_id"] == first.generation_id
                        assert attempts[0]["group_version"] == initial["group_version"]
                        assert (await eligibility(case))["can_resend"]
                    else:
                        assert reply.headers["content-type"].startswith("text/event-stream")
                child.stdin.write((json.dumps({"type": reply.headers["content-type"], "body": reply.text}) + "\n").encode())
                await child.stdin.drain()
            assert await child.wait() == 0
    finally:
        if child.returncode is None:
            child.stdin.close()
            try:
                await asyncio.wait_for(child.wait(), 5)
            except TimeoutError:
                child.kill()
                await child.wait()
    assert len(attempts) == 3
    current = await eligibility(case)
    assert current["group_id"] != initial["group_id"]
    assert all(i["group_id"] == current["group_id"] for i in attempts[1:])
    assert current["retry_denied_reason"] == "limit" and not current["can_resend"]
    # 重放已受理的完整原请求，不走前端的新点击路径。
    for body in attempts[1:]:
        replay = await client.post("/api/chat/resend", json=body)
        assert replay.headers["content-type"].startswith("text/event-stream")
        assert json.loads(replay.text.splitlines()[0][6:])["request_id"] == body["client_resend_id"]
    assert await eligibility(case) == current
    async with sessions() as db:
        assert list(await db.scalars(select(ConversationLog.content).order_by(ConversationLog.sort_seq))) == [
            "第一组的请求", "第二组的请求"]
        assert list(await db.scalars(select(ChatResendQuota.accepted_count))) == [2]
        groups = list(await db.scalars(select(ChatGroupAttempt.group_id)))
        assert len(groups) == 4 and groups.count(current["group_id"]) == 3
