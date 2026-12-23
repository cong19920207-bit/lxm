"""STEP-028 核对服务开放、声明和实际交付。未调用真实 ASR 或 TTS。"""
from types import SimpleNamespace
from unittest.mock import AsyncMock
import secrets

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from backend.models import AdminConfig, ChatGroupAttempt
from backend.routers import chat, chat_voice_media as media
from backend.services import chat_voice_context as ctx, chat_voice_synthesis as synthesis
from backend.services.chat_voice_capabilities import CONFIG_KEY, browser_terminal
from backend.services.chat_voice_decision import authorize
from backend.services.chat_voice_arrangement import prepare_delivery
from backend.services.chat_voice_delivery import prepare
from backend.services.chat_voice_reply import inspect_reply
from backend.utils.auth_middleware import get_current_user
from tests.test_chat_voice_admission import case, path, runtime
from tests.test_chat_voice_decision import mysql, prepare as start
from tests.test_chat_voice_synthesis import published, credentials, Provider, verified, cap
from tests.test_chat_voice_delivery import commit, SAFE
from tests.test_chat_voice_drafts import prepared, settings, row
from tests.test_chat_voice_reply import response


UA = "Mozilla/5.0 (Macintosh) Chrome/131.0.0.0 Safari/537.36"
URL = "/api/chat/voice/capabilities"


@pytest.mark.parametrize("ua,terminal", [
    (UA, "desktop_chrome"), ("iPhone Version/17 Safari/604.1", "iphone_safari"),
    ("Android Chrome/120 Mobile", "android_chrome"), ("iPhone MicroMessenger/8.1", "wechat"),
    ("iPhone CriOS/122 Safari/615", "ios_chrome"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15 "
     "(KHTML, like Gecko) CriOS/131.0.6778.154 Mobile/15E148 Safari/604.1", "ios_chrome"),
    ("iPad CriOS/131 Mobile Safari/604", "ios_chrome"),
    ("iPhone CriOS/131 Mobile Safari/604 MicroMessenger/8", "wechat"),
    ("iPhone FxiOS/131 Mobile Safari/604", None), ("Android Chrome/123 EdgA/123", None),
    ("Android; wv) Chrome/123", None), ("other", None)])
def test_terminal(ua, terminal):
    assert browser_terminal(ua) == terminal


@pytest.mark.asyncio
async def test_directions_and_unauthenticated(prepared, monkeypatch):
    maker, _ = prepared
    app = FastAPI()
    app.include_router(media.router)
    monkeypatch.setattr(media, "async_session_maker", maker)
    monkeypatch.setenv("CHAT_VOICE_PLAYBACK_SECRET", secrets.token_hex(32))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"user-agent": UA}) as client:
        assert (await client.get(URL)).status_code == 401
        app.dependency_overrides[get_current_user] = lambda: 1
        for index, (a,b) in enumerate([(True,True), (True,False), (False,True), (False,False)]):
            if index:
                async with maker.begin() as db:
                    prev = await db.scalar(select(AdminConfig).filter_by(config_key=CONFIG_KEY, is_active=True))
                    prev.is_active = False
                    db.add(row(CONFIG_KEY, index+1, settings(a,b)))
            result = await client.get(URL)
            assert "no-store" in result.headers["cache-control"]
            assert result.json()["data"] == dict(version=1, config_version=index+1, terminal="desktop_chrome",
                can_record=a, can_reply=b, min_seconds=1, max_seconds=60, protocol="chat.voice.v1",
                format="pcm_s16le", rate=16000, channels=1)
            other = (await client.get(URL, headers={"user-agent":"iPhone Version/14 Safari/605"})).json()["data"]
            assert not other["can_record"] and not other["can_reply"]
        assert (await client.post(URL, json={"mode":"always"})).status_code == 405


@pytest.mark.asyncio
@mysql
async def test_text_input_can_receive_speech_without_permission(case, published, cap, monkeypatch):
    sessions, _, client = case
    client.headers["user-agent"] = UA
    async def stream(*args):
        yield "data: {}\n\n"
    monkeypatch.setattr(chat, "_sse_chat_wait_bundle", stream)
    monkeypatch.setattr(ctx, "load_published", AsyncMock(return_value=published))
    monkeypatch.setattr("backend.services.chat_voice_admin.verification", AsyncMock(return_value=verified(published)))
    monkeypatch.setattr("backend.services.step5_5_service.text_gate", AsyncMock(return_value="disabled"))
    monkeypatch.setattr("backend.services.chat_voice_processing.llm_client.chat_completion",
                        AsyncMock(side_effect=AssertionError("unexpected model request")))
    monkeypatch.setattr(synthesis, "current_capability", AsyncMock(return_value=cap))
    provider = Provider(1200)
    monkeypatch.setattr(synthesis, "ChatTTS", lambda: provider)
    declaration = dict(version=1, can_play=True)
    for invalid in ({"reply_mode":"voice"}, {"can_play":1}, {"version":2}, {"listening_state_action":"restore"}):
        assert (await client.post("/api/chat/send", json=dict(content="文字", client_message_id="test",
            voice_capability=declaration | invalid))).status_code == 422
    for n, (text,kind,mode) in enumerate([("这条请打字","text_only","text"),("用声音说晚安","prefer_voice","voice")]):
        key = f"key{n}"
        result = await client.post("/api/chat/send", json=dict(content=text, client_message_id=key,
                                                               voice_capability=declaration))
        assert result.status_code == 200
        ad = SimpleNamespace(generation_id=runtime.dispatch.call_args.args[1])
        h, plan = await start(case, ad, usable=False)
        assert plan.turn.capability.can_reply and not plan.turn.capability.can_record
        async with sessions() as db:
            assert (await db.get(ChatGroupAttempt, h.generation_id)).playback == dict(
                terminal="desktop_chrome", can_play=True)
        checked = inspect_reply(response("晚安", voice_request=kind, reply_mode=mode, need_voice_processing=False))
        decision = await authorize(sessions,h,plan,checked,safe=True)
        assert decision.permission.voice == (mode == "voice")
        arrangement = await prepare_delivery(sessions,h,plan,checked,decision,{},SAFE)
        assert await commit(await prepare(sessions,h,plan,checked,decision,arrangement,SAFE)) == "success"
        delivered = (await client.get(path(key))).json()["data"]["result"]["messages"]
        assert [m["type"] for m in delivered] == [mode]
    assert len(provider.calls) == 1
