"""本人媒体接口。JWT、ASGI、独立 MySQL 与内存私有桶。"""
import asyncio
from datetime import datetime, timezone, timedelta
import logging
import secrets
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import jwt
import pytest
from sqlalchemy import select, func

from backend.models import ChatVoiceMessage as Audio, ConversationLog, User
from backend.routers import chat_voice_media as media
from backend.services.chat_voice_storage import revoke
from backend.utils import auth_middleware, jwt_handler
from tests.test_chat_voice_admission import case, path
from tests.test_chat_voice_decision import mysql
from tests.test_chat_voice_projection import build, PRIVATE, INPUT
from tests.test_chat_voice_synthesis import cap, published, credentials


pytestmark = [pytest.mark.asyncio, mysql]
BASE = "/api/chat/voice/"
HEADER = "X-Chat-Voice-Ticket"


def auth(uid):
    return {"Authorization": "Bearer " + jwt_handler.create_token(uid)}


def private(result, code=200):
    assert result.status_code == code
    assert result.headers["cache-control"] == "private, no-store"
    if "application/json" in result.headers.get("content-type", ""):
        return result.json()["data"] if code == 200 else result.json()
    return result.content


async def setup(case, cap, monkeypatch):
    sessions, storage, client = case
    ad, body = await build(case, cap, monkeypatch, input_kind="voice")
    app = client._transport.app
    app.include_router(media.router)
    app.dependency_overrides.pop(auth_middleware.get_current_user)
    monkeypatch.setattr(media, "async_session_maker", sessions)
    monkeypatch.setenv("CHAT_VOICE_PLAYBACK_SECRET", secrets.token_hex(32))
    secret = secrets.token_hex(32)
    monkeypatch.setattr(jwt_handler, "get_jwt_secret", lambda: secret)
    monkeypatch.setattr(auth_middleware, "get_redis", AsyncMock(return_value=AsyncMock(get=AsyncMock(return_value=None))))
    client.headers.update(auth(1))
    status = (await client.get(path(ad.request_id))).json()["data"]
    user = status["source_messages"][0]["voice"]["audio_id"]
    reply = status["result"]["messages"][0]
    return client, user, reply["voice"]["audio_id"], reply["id"], path(ad.request_id), body["voice_draft_id"]


async def test_actual_play_and_view_independent_of_read(case, cap, monkeypatch, caplog):
    client, user, bot, mid, status, _ = await setup(case, cap, monkeypatch)
    caplog.set_level(logging.INFO)
    tickets = []
    for uid, content, label in [(user, INPUT, "语音识别结果"), (bot, PRIVATE, None)]:
        root = BASE + uid
        assert private(await client.get(root + "/transcript")) == {"id": uid, "label": label, "content": content}
        issued = private(await client.get(root + "/play"))
        tickets.append(issued["ticket"])
        assert issued["expires_in"] == 300 and issued["url"] == root + "/audio"
        assert private(await client.get(issued["url"], headers={HEADER: issued["ticket"]}))
        async with case[0]() as db:
            row = await db.get(Audio, uid)
            assert row.heard_at is None and row.transcript_viewed_at is None
    private(await client.post(BASE + user + "/listened"), 404)
    route = BASE + bot + "/transcript-viewed"
    first = private(await client.post(route))
    assert first == private(await client.post(route)) == {"id": bot, "viewed": True}
    async with case[0]() as db:
        row = await db.get(Audio, bot)
        assert row.heard_at is None and row.transcript_viewed_at
        viewed = row.transcript_viewed_at
    assert not (await client.get(status)).json()["data"]["result"]["messages"][0]["voice"]["is_listened"]
    route = BASE + bot + "/listened"
    for answer in await asyncio.gather(*(client.post(route) for _ in range(3))):
        assert private(answer) == {"id": bot, "is_listened": True}
    async with case[0]() as db:
        played = (await db.get(Audio, bot)).heard_at
        assert played
    synced = (await client.get(status, headers=auth(1))).json()["data"]["result"]["messages"][0]
    assert synced["voice"]["is_listened"] and not synced["is_read"]
    assert (await client.post(f"/api/chat/messages/assistant/{mid}/read")).json()["data"]["is_read"]
    private(await client.post(route))
    private(await client.post(BASE + bot + "/transcript-viewed"))
    async with case[0]() as db:
        row = await db.get(Audio, bot)
        assert row.heard_at == played and row.transcript_viewed_at == viewed
        assert (await db.get(ConversationLog, mid)).reply_is_read
        assert await db.scalar(select(func.count()).select_from(ConversationLog)) == 4
    for sensitive in (*tickets, PRIVATE, INPUT, "fake-verified", client.headers["Authorization"], row.object_key):
        assert sensitive not in caplog.text


async def test_same_denial_across_accounts_and_kinds(case, cap, monkeypatch):
    client, user, bot, mid, _, draft = await setup(case, cap, monkeypatch)
    ticket = private(await client.get(BASE + bot + "/play"))["ticket"]
    private(await client.get(BASE + user + "/audio", headers={HEADER: ticket}), 404)
    for method, endpoint in [("GET", "/play"), ("GET", "/audio"), ("GET", "/transcript"),
                             ("POST", "/listened"), ("POST", "/transcript-viewed")]:
        answers = [private(await client.request(method, BASE + key + endpoint,
                    headers={**auth(2), HEADER: ticket}), 404)
                   for key in [user, bot, draft, str(uuid4()), str(mid)]]
        assert all(x == answers[0] for x in answers)
    async with case[0].begin() as db:
        (await db.get(User, 1)).is_banned = True
    private(await client.get(BASE + bot + "/audio", headers={HEADER: ticket}), 404)
    private(await client.get(BASE + bot + "/transcript"), 404)
    client.headers.pop("authorization")
    private(await client.get(BASE + bot + "/play"), 401)
    private(await client.get(BASE + user + "/transcript"), 401)


async def test_forward_history_syncs_listened_without_new_messages(case, cap, monkeypatch):
    client, user, bot, mid, _, _ = await setup(case, cap, monkeypatch)
    url = "/api/chat/timeline"
    first = (await client.get(url)).json()["data"]
    assert "listened_ids" not in first
    after = first["items"][-1]["sort_seq"]
    wanted = [mid, mid, first["items"][0]["id"], 2147483647]

    async def check(uid, expected):
        response = await client.get(url, params={"after": after, "heard_id": wanted}, headers=auth(uid))
        assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
        data = response.json()["data"]
        assert data["items"] == [] and data["listened_ids"] == expected
        assert not any(value in response.text for value in (user, bot, PRIVATE, INPUT))

    await check(1, [])
    private(await client.post(BASE + bot + "/transcript-viewed"))
    await check(1, [])
    private(await client.post(BASE + bot + "/listened"))
    await check(1, [mid])
    await check(2, [])
    async with case[0].begin() as db:
        assert not (await db.get(ConversationLog, mid)).reply_is_read
        await revoke(db, 1, bot)
    await check(1, [])
    for invalid in ([0], [mid] * 51):
        assert (await client.get(url, params={"after": after, "heard_id": invalid})).status_code == 422


async def test_ranges_expiry_renewal_and_revocation(case, cap, monkeypatch):
    client, user, bot, *_ = await setup(case, cap, monkeypatch)
    root = BASE + bot
    issued = private(await client.get(root + "/play"))
    ticket, url = issued["ticket"], issued["url"]
    raw = b"fake-verified"
    for span, start, stop in [("2-4", 2, 5), ("-3", 10, 13), ("2-", 2, 13), ("0-99", 0, 13)]:
        res = await client.get(url, headers={HEADER: ticket, "Range": "bytes=" + span})
        assert private(res, 206) == raw[start:stop]
        assert res.headers["Content-Range"] == f"bytes {start}-{stop-1}/{len(raw)}"
    for span in ["-", "5-3", "-0", "14-", "1-2,4-5"]:
        private(await client.get(url, headers={HEADER: ticket, "Range": "bytes=" + span}), 416)
    with patch.object(jwt.api_jwt, "datetime") as clock:
        clock.now.return_value = datetime.now(timezone.utc) + timedelta(seconds=301)
        assert private(await client.get(url, headers={HEADER: ticket}), 403)["detail"] == "请刷新播放凭据"
    refreshed = private(await client.get(root + "/play"))["ticket"]
    assert refreshed != ticket
    assert private(await client.get(url, headers={HEADER: refreshed})) == raw
    async with case[0].begin() as db:
        await revoke(db, 1, bot)
    for key in (ticket, refreshed):
        private(await client.get(url, headers={HEADER: key, "Range": "bytes=4-"}), 410)
    for suffix in ("/play", "/transcript"):
        assert private(await client.get(root + suffix), 410)["detail"] == "语音已失效"
    for suffix in ("/listened", "/transcript-viewed"):
        private(await client.post(root + suffix), 410)
    async with case[0]() as db:
        row = await db.get(Audio, bot)
        assert row.heard_at is None and row.transcript_viewed_at is None


async def test_revoke_during_read_and_unavailable_storage(case, cap, monkeypatch):
    sessions, storage, _ = case
    client, _, bot, *_ = await setup(case, cap, monkeypatch)
    root = BASE + bot
    issued = private(await client.get(root + "/play"))
    loop = asyncio.get_running_loop()
    read = storage.read

    async def remove():
        async with sessions.begin() as db:
            await revoke(db, 1, bot)

    def concurrent(*args):
        data = read(*args)
        asyncio.run_coroutine_threadsafe(remove(), loop).result(timeout=5)
        return data

    monkeypatch.setattr(storage, "read", concurrent)
    private(await client.get(issued["url"], headers={HEADER: issued["ticket"]}), 410)
    monkeypatch.delenv("CHAT_VOICE_PLAYBACK_SECRET")
    private(await client.get(root + "/play"), 503)
