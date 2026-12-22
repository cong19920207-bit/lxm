"""普通聊天事实校验只管回复，独立于语音发布、内容安全和预约写入。"""
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from backend.services import chat_memory_pipeline as pipeline, step5_reply_config as replies
from backend.services import chat_prompt_governance as gov, chat_prompt_preview as lab
from backend.services.chat_voice_reply import permit
from backend.services.memory_effective_config import _request_profiles
from tests.chat_voice_admin_support import AdminOperationLog, admin_app
from tests.test_chat_voice_arrangement import packed, reviewed, setup, text, voice
from tests.test_chat_voice_reply import plan

API = "/api/admin/chat-voice/config"
SWITCH = API + "/fact-check"
CONSISTENCY = API + "/voice-consistency"
pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("words,reply,reason", [
    ("晚安。", "你家附近新开了一家花店。", "unsupported_fact"),
    ("明天去图书馆。", "已经帮你设置好提醒啦。", "reminder_claim"),
    ("帮我拒绝他，别揽别的活。", "下次我帮你写。", "extra_commitment"),
])
@pytest.mark.parametrize("path", ["text", "direct", "voice"])
async def test_switch_controls_original_processed_and_fallback(words, reply, reason, path):
    for enabled in (False, True):
        current = plan(words, fact_check=enabled)
        bundle = setup(reply, context=current, path=path)
        _, checked, decision = bundle
        def authorize(safe):
            return permit(checked, decision.request, decision.targets, plan=current,
                          capability=current.turn.capability, restricted=False, safe=safe)
        assert authorize(False).reason == "content_blocked"
        choice = authorize(True)
        raw = packed(voice(reply)) if path == "voice" else None
        result = await reviewed(bundle, raw)
        if enabled:
            assert choice.route == "failed" and choice.reason == reason
            assert result.reason == reason and not result.items
        else:
            assert choice.route != "failed"
            assert [m.content for m in result.items] == [reply]
            assert [m.content for m in (await reviewed(bundle, reason="timeout")).items] == [reply]
            if path == "voice":
                assert result.source == "processed"


async def test_fact_check_off_alone_keeps_voice_consistency():
    bundle = setup("明天见。", context=plan("聊聊天",voice_consistency=True))
    result = await reviewed(bundle, packed(voice("下周见。")))
    assert result.reason == "changed_content" and [m.content for m in result.items] == ["明天见。"]


async def test_voice_consistency_switch_is_independent_and_pinned(monkeypatch):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    monkeypatch.setenv("CHAT_VOICE_ENV", "local")
    async with admin_app() as (client,maker):
        client.headers["Authorization"] = "Bearer observer"
        initial = (await client.get(API)).json()["data"]
        assert initial["voice_consistency"] == {"enabled":False, "version":0}
        async with maker() as db:
            default = replies.resolve(*(await replies.chat_version(db,NS(memory_router_trace=None))))
        change = {"enabled":True, "version":0}
        assert (await client.post(CONSISTENCY,json=change)).status_code == 403
        client.headers["Authorization"] = "Bearer tech_ops"
        assert (await client.post(CONSISTENCY,json={**change,"enabled":0})).json()["code"] != 0
        assert (await client.post(CONSISTENCY,json=change)).json()["data"] == {"enabled":True,"version":1}
        assert (await client.post(CONSISTENCY,json=change)).json()["code"] != 0
        changed = (await client.get(API)).json()["data"]
        assert changed["fact_check"] == initial["fact_check"]
        assert changed["polish"] == initial["polish"]
        gen = NS(memory_router_trace=None)
        async with maker() as db:
            first = replies.resolve(*(await replies.chat_version(db,gen)))
            preview,budget = await lab.parameters(db,gov.VOICE,None)
        client.headers["Authorization"] = "Bearer super_admin"
        assert (await client.post(CONSISTENCY,json={"enabled":False,"version":1})).json()["data"] == {
            "enabled":False,"version":2}
        async with maker() as db:
            reclaimed = replies.resolve(*(await replies.chat_version(db,gen)))
            following = replies.resolve(*(await replies.chat_version(db,NS(memory_router_trace=None))))
            logs = (await db.scalars(select(AdminOperationLog).where(
                AdminOperationLog.action=="voice_consistency"))).all()
            assert len(logs)==2
        for config,enabled in ((default,False),(first,True),(preview,True),(reclaimed,True),(following,False)):
            ctx,*_ = await lab.build("process",config,budget)
            assert ctx.audit()["voice_consistency_enabled"] is enabled
            source = setup("好呀。","我在呢。",context=ctx,kind="prefer_voice")
            result = await reviewed(source,packed(voice("好呀，我在听呢。")))
            if enabled:
                assert result.reason == "changed_content" and result.source == "original"
            else:
                assert result.reason == "accepted" and result.source == "processed"
                assert [(m.type,m.content) for m in result.items]==[("voice","好呀，我在听呢。")]


async def test_voice_consistency_off_retains_safety_verbatim_layout_and_text_polish():
    ctx = plan("聊聊天。")
    ctx = replace(ctx,turn=replace(ctx.turn,templates={"voice_consistency_enabled":False}))
    group = setup("我在呢。",context=ctx)
    safety = AsyncMock(side_effect=[(False,"blocked"),(True,"")])
    rejected = await reviewed(group,packed(voice("这是一条被拦截的加工稿。")),safety=safety)
    assert rejected.reason=="unsafe" and rejected.source=="original" and safety.await_count==2
    assert (await reviewed(group,packed(voice("你好。"),text("你好。")))).source=="original"
    assert (await reviewed(group,packed(voice("https://example.com/")))).source=="original"
    quote = plan("用语音逐字读「周三不去」。")
    quote = replace(quote,turn=replace(quote.turn,templates=ctx.turn.templates))
    changed = await reviewed(setup("周三不去",context=quote),
        packed(voice("周三去"),target_map={"t1":[1]}))
    assert changed.source=="original" and [m.content for m in changed.items]==["周三不去"]
    polished = await reviewed(setup("周三不去",context=ctx,path="text"),
                              '[{"type":"text","content":"周三去"}]')
    assert polished.reason=="changed_content" and polished.items[0].content=="周三不去"


async def test_admin_default_permissions_version_audit_and_frozen_turn(monkeypatch):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    monkeypatch.setenv("CHAT_VOICE_ENV", "local")
    async with admin_app() as (client, maker):
        async def toggle(enabled, version, **extra):
            return await client.post(SWITCH, json={"version": version, "enabled": enabled, **extra})
        for role in ("observer", "ops_admin", "ai_trainer"):
            client.headers["Authorization"] = "Bearer " + role
            assert (await client.get(API)).json()["data"]["fact_check"] == {"enabled": False, "version": 0}
            assert (await toggle(True, 0)).status_code == 403
        client.headers["Authorization"] = "Bearer tech_ops"
        assert (await toggle("false", 0)).json()["code"] != 0
        assert (await toggle(True, False)).json()["code"] != 0
        assert (await toggle(True, 0, config={})).json()["code"] != 0
        assert (await toggle(True, 0)).json()["data"] == {"enabled": True, "version": 1}
        gen = NS(memory_router_trace=None)
        async with maker() as db:
            first = replies.resolve(*(await replies.chat_version(db, gen)))
            assert first.templates["fact_check_enabled"] is True
            selected, budget = await lab.parameters(db, gov.VOICE, None)
            assert selected.templates["fact_check_enabled"] is True
        client.headers["Authorization"] = "Bearer super_admin"
        assert (await toggle(False, 0)).json()["code"] != 0
        assert (await toggle(False, 1)).json()["data"] == {"enabled": False, "version": 2}
        status = (await client.get(API)).json()["data"]
        assert status["fact_check"] == {"enabled": False, "version": 2}
        assert status["version"] == 0 and status["revision"] == 0 and status["polish"]
        async with maker() as db:
            original = replies.resolve(*(await replies.chat_version(db, gen)))
            fresh = replies.resolve(*(await replies.chat_version(db, NS(memory_router_trace=None))))
            assert original == first and fresh.templates["fact_check_enabled"] is False
            audit = (await db.scalars(select(AdminOperationLog).where(
                AdminOperationLog.action == "fact_check"))).all()
            assert len(audit) == 2
        for settings, enabled in ((original, True), (fresh, False)):
            bound, *_ = await lab.build("direct", settings, budget)
            assert bound.audit()["fact_check_enabled"] is enabled
            result = await reviewed(setup("你家附近新开了一家花店。", context=bound, path="direct"))
            assert (result.reason == "unsupported_fact") is enabled
            assert bool(result.items) is not enabled


@pytest.mark.parametrize("remaining,expected", [(170, 90), (74, 69)])
async def test_only_step5_gains_90_seconds_with_commit_reserve(monkeypatch, remaining, expected):
    encoder = NS(encoder_version="test", profile={"statistics_sha256":"s", "corpus_sha256":"c"})
    profiles = _request_profiles(pipeline.environment.LITE_MODEL, encoder, "test")
    assert profiles["timeouts_ms"]["reply_call"] == 60000  # Step8 预约消息
    cfg = NS(profiles=profiles, reply_settings=replies.resolve(None), reply_model="sample")
    assembled = (NS(), None, cfg, None, None, 1000 + remaining)
    monkeypatch.setattr(pipeline, "time", NS(monotonic=lambda: 1000))
    monkeypatch.setattr(pipeline, "assemble_main_prompt", AsyncMock(return_value=assembled))
    monkeypatch.setattr(pipeline, "reserve_prompt", AsyncMock(return_value=NS()))
    handle = NS(user_id=1, generation_id="test", owner="test", deadline_at=None)
    *_, deadline = await pipeline.build_main_prompt(handle)
    assert deadline == 1000 + expected
