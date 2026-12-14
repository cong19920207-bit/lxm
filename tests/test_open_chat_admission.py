"""Verify shared H5 / Open submission limits and recovery against disposable MySQL."""
import asyncio
import os

import pytest
from sqlalchemy import func, select

from backend.models.conversation_log import ConversationLog
from backend.services import chat_lifecycle
from tests.open_chat_fixtures import api_case, seed
from tests.open_mysql_fixtures import mysql_sessions

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("RUN_M3_MYSQL_TESTS") != "1", reason="isolated MySQL opt in"),
]


async def test_open_submission_status_key_reuse(api_case):
    client, _, _, model, *_ = api_case
    base = "/api/open/v1/chat/"
    key = "abc/reply+key"
    headers = {"Idempotency-Key": key}
    sent = await client.post(base + "send", headers=headers, json={"content": " test "})
    assert sent.json()["code"] == 0
    status = await client.get(base + "submissions/send/" + chat_lifecycle.encode_request_id(key))
    assert status.json()["code"] == 0
    info = status.json()["data"]
    assert info["processing_state"] == "success" and info["request_id"] == key
    assert info["result"]["round_id"] == sent.json()["data"]["round_id"]
    replay = await client.post(base + "send", headers=headers, json={"content": "test"})
    assert replay.json() == sent.json()
    assert model.await_count == 1


async def test_shared_queue_limit_under_concurrent_submission(mysql_sessions):
    uid = await seed(mysql_sessions)

    async def submit(n):
        async with mysql_sessions() as db:
            try:
                await chat_lifecycle.admit(
                    db, uid, "send", f"request-{n}", content=f"msg-{n}", channel="open" if n % 2 == 0 else "h5"
                )
            except chat_lifecycle.AdmissionError as exc:
                return exc.code
            return 0

    results = await asyncio.gather(*(submit(i) for i in range(8)))
    assert sorted(results) == [0] * 5 + [10104] * 3
    async with mysql_sessions() as db:
        count = select(func.count()).select_from(ConversationLog).where(ConversationLog.user_id == uid)
        assert await db.scalar(count) == 5
