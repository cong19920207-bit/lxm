"""在隔离库模拟生产放行，不访问外部服务，不登记分端验收。"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import subprocess
from threading import Event
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select

from backend.constants.realtime_voice_config import VOICE_CALL_CONFIG_KEY
from backend.models import AdminConfig
from backend.routers import chat_voice_media
from backend.services import chat_voice_capabilities as cap, chat_voice_ffmpeg as codec
from backend.services.chat_voice_storage import VoiceStorage, StorageError
from tests.chat_voice_admin_support import AdminOperationLog, provide_proofs, svc
from tests.test_chat_voice_admin import API, post, studio, credentials, CONTEXT
from tests.test_chat_voice_local_preview import capabilities

REQUEST = dict(version=1, revision=1, reason="范围调整")
CONFIRM = dict(**REQUEST, confirm="RELEASE V2")
WINDOW = "CHAT_VOICE_ACCEPTANCE_WINDOW"
AGENTS = ("Chrome/131 Safari/537", "iPhone Version/18 Mobile Safari/604", "Android Chrome/129 Mobile")
NEW_AGENTS = {"wechat": "iPhone MicroMessenger/8.1", "ios_chrome": "iPhone CriOS/131 Mobile Safari/604"}
ALL_AGENTS = dict(zip(("desktop_chrome", "iphone_safari", "android_chrome"), AGENTS)) | NEW_AGENTS
SIDES = ("recording", "reply")


@pytest_asyncio.fixture
async def pending(studio, monkeypatch):
    return await seed_pending(*studio, monkeypatch)


async def seed_pending(client, maker, monkeypatch):
    for k, v in dict(CHAT_VOICE_ENV="production", CHAT_VOICE_PLAYBACK_SECRET="x"*48,
                     DOUBAO_S2S_APP_ID="test", DOUBAO_S2S_ACCESS_KEY="test",
                     CHAT_VOICE_ACCEPTANCE_WINDOW="1:1:5:1800000000").items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(cap, "time", lambda: 1800000001)
    monkeypatch.setattr(VoiceStorage, "configured", lambda env: VoiceStorage(None, env))
    monkeypatch.setattr(chat_voice_media, "async_session_maker", maker)
    async with maker.begin() as db:
        voice = await db.scalar(select(AdminConfig).where(AdminConfig.config_key == VOICE_CALL_CONFIG_KEY))
        voice.version = 5
    cfg = dict(environment="production", asr_ref="doubao_s2s", tts_ref="doubao_s2s")
    await post(client, "draft", config=cfg)
    await provide_proofs(maker, terminals=[])
    assert (await post(client, "test", revision=1))["passed"]
    await post(client, "publish", revision=1, confirm="CONFIRM")
    cfg["terminals"] = {t: {s: {"mode":"all"} for s in ("recording", "reply")}
                        for t in ("desktop_chrome", "android_chrome", "iphone_safari")}
    await post(client, "draft", version=1, config=cfg)
    return client, maker


async def release(client):
    result = await post(client, "test", **REQUEST)
    assert not result["passed"] and len(result["missing"]) == 6
    panel = (await client.get(API)).json()["data"]
    assert panel["manual_available"] and not panel["tested"]
    result = await post(client, "manual-publish", **CONFIRM)
    assert result["manual_published"] and not result["passed"] and len(result["missing"]) == 6


@pytest.mark.asyncio
@pytest.mark.parametrize("first", ["recording", "reply"])
async def test_explicit_release_and_separate_revocation(pending, monkeypatch, first):
    client, maker = pending
    await post(client, "manual-publish", 20022, **CONFIRM)
    await post(client, "test", **REQUEST)
    await post(client, "publish", 20022, confirm="CONFIRM", **REQUEST)
    await post(client, "manual-publish", 20021, confirm="CONFIRM", **REQUEST)
    client.headers["Authorization"] = "Bearer tech_ops"
    assert "manual_available" not in (await client.get(API)).json()["data"]
    await post(client, "manual-publish", 20022, **CONFIRM)
    client.headers["Authorization"] = "Bearer super_admin"
    await release(client)
    await post(client, "manual-publish", 20072, **CONFIRM)
    monkeypatch.delenv(WINDOW)
    panel = (await client.get(API)).json()["data"]
    assert len(panel["manual_active"]) == 6 and panel["version"] == 2
    assert "acceptance_window" not in panel and "manual_available" not in panel
    pub = await cap.load_published("production", maker)
    async with maker() as db:
        assert not await db.scalar(select(AdminConfig.id).where(AdminConfig.config_key.like("chat_voice_terminal_%")))
        audit = await db.scalar(select(AdminOperationLog).where(AdminOperationLog.action == "manual-publish"))
        assert "分端验收未完成" in audit.target_description and "播放与恢复" in audit.after_value
        proof = await svc.verification(db, pub, CONTEXT.terminal)
        assert not proof.input_passed and not proof.output_passed
        for uid in (1, 8, 700):
            c = cap.decide(pub, replace(CONTEXT, user_id=uid), proof)
            assert c.can_record and c.can_reply and not c.styles
        for field in ("notice_accepted", "mic_authorized", "can_record", "h5_chat"):
            assert not cap.decide(pub, replace(CONTEXT, **{field:False}), proof).can_record
        for field in ("can_play", "time_available", "h5_chat"):
            assert not cap.decide(pub, replace(CONTEXT, **{field:False}), proof).can_reply
        assert not cap.decide(pub, replace(CONTEXT, user_id=None), proof).can_reply
    for agent in (*AGENTS, "MicroMessenger/8 Chrome/131", "unknown"):
        a = await capabilities(1, agent)
        assert a["can_record"] == a["can_reply"] == (agent in AGENTS)
    for version, side in ((2, first), (3, "reply" if first == "recording" else "recording")):
        await post(client, "rollback", version=version, direction=side, target_version=1)
        assert (await post(client, "test", version=version, revision=1))["passed"]
        await post(client, "publish", version=version, revision=1, confirm="CONFIRM")
        for agent in AGENTS:
            a = await capabilities(1, agent)
            assert a["can_record"] == (version == 2 and first == "reply")
            assert a["can_reply"] == (version == 2 and first == "recording")
    await post(client, "rollback", version=4, direction=first, target_version=2)
    assert not (await post(client, "test", version=4, revision=1, reason="范围调整"))["passed"]
    assert "manual_available" not in (await client.get(API)).json()["data"]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["expired", "secret", "storage", "service", "revision", "model"])
async def test_recheck_before_release(pending, monkeypatch, change):
    client, maker = pending
    await post(client, "test", **REQUEST)
    if change == "expired":
        monkeypatch.setattr(cap, "time", lambda: 1800086400)
    if change == "secret":
        monkeypatch.setenv("CHAT_VOICE_PLAYBACK_SECRET", "short")
    if change == "storage":
        def unavailable(env):
            raise StorageError("unavailable")
        monkeypatch.setattr(VoiceStorage, "configured", unavailable)
    if change == "service":
        monkeypatch.setenv("DOUBAO_S2S_ACCESS_KEY", "changed")
    if change == "model":
        from backend.services import chat_voice_acceptance
        async def changed(*a, **kw):
            return "changed"
        monkeypatch.setattr(chat_voice_acceptance, "prompt_revision", changed)
    if change == "revision":
        cfg = (await client.get(API)).json()["data"]["draft"]
        cfg["terminals"]["wechat"]["reply"]["mode"] = "all"
        await post(client, "draft", config=cfg, **REQUEST)
        await post(client, "test", **(REQUEST | {"revision":2}))
    await post(client, "manual-publish", 20022, **(CONFIRM | {"revision":2 if change=="revision" else 1}))
    assert (await cap.load_published("production", maker)).version == 1


@pytest.mark.asyncio
async def test_terminal_review_retires_only_the_reviewed_side(pending):
    from backend.services import chat_voice_acceptance as review
    client, maker = pending
    await release(client)
    actor = SimpleNamespace(id=1, role="super_admin", is_active=True, is_locked=False, username="fixture")
    for mode in ("all", "off"):
        async with maker.begin() as db:
            target = await review.target(db, "desktop_chrome", "reply")
            await review.register(db, actor, target, report_sha256="a"*64, scope=cap.Scope(mode=mode),
                                  checks=review.REQUIRED["reply"])
        desktop = await capabilities(1)
        assert desktop["can_record"] and desktop["can_reply"] == (mode == "all")
        assert (await capabilities(1, AGENTS[1]))["can_reply"]


@pytest.mark.asyncio
async def test_loss_of_private_storage_and_service_after_release(pending, monkeypatch):
    client, maker = pending
    await release(client)
    def unavailable(env):
        raise StorageError("unavailable")
    with monkeypatch.context() as m:
        m.setattr(VoiceStorage, "configured", unavailable)
        c = await capabilities(1)
        assert not c["can_record"] and not c["can_reply"]
    async with maker.begin() as db:
        pub = (await svc.state(db)).live
        await svc.record(db, svc.service_key(pub, "reply"), {"standard":False}, "fixture")
    c = await capabilities(1)
    assert c["can_record"] and not c["can_reply"]
    await provide_proofs(maker, terminals=[])
    assert not (await capabilities(1))["can_reply"]


@pytest_asyncio.fixture
async def deployed(pending, monkeypatch):
    client, maker = pending
    await release(client)
    monkeypatch.delenv(WINDOW)
    # 生产 V2 及旧草稿没有 ios_chrome 字段，已有许可是六个服务与分端报告的摘要。
    async with maker.begin() as db:
        import json
        from backend.services.chat_voice_acceptance import binding, prompt_revision
        state = await svc.state(db)
        old = json.loads(state.history[2].config_value)
        old["terminals"].pop("ios_chrome", None)
        state.history[2].config_value = svc.encode(old)
        pins = (await svc.read_proof(db, "chat_voice_manual_release_v2"))["bindings"]
        assert len(pins) == 6
        for k, pin in pins.items():
            _, t, side = k.split(".")
            service = await svc.internal(db, svc.service_key(state.live, side))
            prompt = await prompt_revision(db) if side == "reply" else None
            assert pin == svc.digest([binding(t, side, service, prompt), None])
    return client, maker


async def edit(client, changes):
    p = (await client.get(API)).json()["data"]
    cfg = p["draft"]
    for (t, side), value in changes.items():
        cfg["terminals"][t][side] = {"mode": value} if isinstance(value, str) else value
    result = await post(client, "draft", config=cfg, version=p["version"], revision=p["revision"])
    return dict(version=p["version"], revision=result["revision"], reason="范围调整")


async def open_both(client):
    # 先保存只有微信的 R1，再将两端收发合并发布。
    await edit(client, {("wechat", side): "all" for side in SIDES})
    req = await edit(client, {("ios_chrome", side): "all" for side in SIDES})
    assert req["revision"] == 2
    result = await post(client, "test", **req)
    assert not result["passed"] and len(result["missing"]) == 4
    p = (await client.get(API)).json()["data"]
    assert p["manual_available"] and not p["tested"] and len(p["manual_active"]) == 6
    assert set(p["manual_paths"]) == {f"terminals.{t}.{side}" for t in NEW_AGENTS for side in SIDES}
    await post(client, "publish", 20022, confirm="CONFIRM", **req)
    await post(client, "manual-publish", 20021, confirm="RELEASE V2", **req)
    client.headers["Authorization"] = "Bearer tech_ops"
    assert "manual_available" not in (await client.get(API)).json()["data"]
    await post(client, "manual-publish", 20022, confirm="RELEASE V3", **req)
    client.headers["Authorization"] = "Bearer super_admin"
    result = await post(client, "manual-publish", confirm="RELEASE V3", **req)
    assert result["manual_published"] and not result["passed"]
    await post(client, "manual-publish", 20072, confirm="RELEASE V3", **req)


async def assert_scopes(disabled=()):
    for t, ua in ALL_AGENTS.items():
        result = await capabilities(1, ua)
        assert result["terminal"] == t
        assert result["can_record"] == ((t, "recording") not in disabled), t
        assert result["can_reply"] == ((t, "reply") not in disabled), t


@pytest.mark.asyncio
async def test_five_independent_terminals_and_repeated_approval(deployed):
    client, maker = deployed
    await assert_scopes({(t, side) for t in NEW_AGENTS for side in SIDES})
    await open_both(client)
    await assert_scopes()
    p = (await client.get(API)).json()["data"]
    assert p["version"] == 3 and p["revision"] == 0 and len(p["manual_active"]) == 10
    async with maker() as db:
        assert not await db.scalar(select(AdminConfig.id).where(AdminConfig.config_key.like("chat_voice_terminal_%")))
        logs = (await db.scalars(select(AdminOperationLog).where(AdminOperationLog.action=="manual-publish")
                                 .order_by(AdminOperationLog.id))).all()
        assert len(logs) == 2 and "ios_chrome" in logs[-1].after_value and "wechat" in logs[-1].after_value
    for t in ALL_AGENTS:
        for side in SIDES:
            req = await edit(client, {(t, side): "off"})
            assert (await post(client, "test", **req))["passed"]
            await post(client, "publish", confirm="CONFIRM", **req)
            await assert_scopes({(t, side)})
            req = await edit(client, {(t, side): "all"})
            confirm = f"RELEASE V{req['version']+1}"
            await post(client, "manual-publish", 20022, confirm=confirm, **req)
            assert not (await post(client, "test", **req))["passed"]
            assert (await client.get(API)).json()["data"]["manual_paths"] == [f"terminals.{t}.{side}"]
            await post(client, "manual-publish", confirm=confirm, **req)
            await assert_scopes()


@pytest.mark.asyncio
async def test_account_scope_and_mixed_formal_release(deployed):
    from backend.services import chat_voice_acceptance as review
    client, maker = deployed
    actor = SimpleNamespace(id=1, role="super_admin", is_active=True, is_locked=False, username="fixture")
    req = await edit(client, {("wechat","reply"): "all", ("ios_chrome","recording"): {"mode":"accounts","accounts":[1]}})
    async with maker.begin() as db:
        target = await review.target(db, "wechat", "reply")
        await review.register(db, actor, target, report_sha256="a"*64, scope=cap.Scope(mode="all"),
                              checks=review.REQUIRED["reply"])
    await post(client, "test", **req)
    assert (await client.get(API)).json()["data"]["manual_paths"] == ["terminals.ios_chrome.recording"]
    await post(client, "manual-publish", confirm="RELEASE V3", **req)
    await assert_scopes({("wechat","recording"), ("ios_chrome","reply")})
    pub = await cap.load_published("production", maker)
    async with maker() as db:
        v = await svc.verification(db, pub, "ios_chrome")
        assert v.manual_recording and not v.input_passed
        assert not cap.decide(pub, replace(CONTEXT, terminal="ios_chrome", user_id=37), v).can_record
        assert not cap.decide(pub, replace(CONTEXT, terminal="ios_chrome", mic_authorized=False), v).can_record
    req = await edit(client, {("wechat","recording"):"all"})
    async with maker.begin() as db:
        target = await review.target(db, "wechat", "recording")
        await review.register(db, actor, target, report_sha256="b"*64, scope=cap.Scope(mode="all"),
                              checks=review.REQUIRED["recording"])
    assert (await post(client, "test", **req))["passed"]
    await post(client, "publish", confirm="CONFIRM", **req)
    await assert_scopes({("ios_chrome","reply")})
    assert len((await client.get(API)).json()["data"]["manual_active"]) == 7


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["model", "secret", "storage", "asr", "tts", "revision", "resource"])
async def test_new_grant_rejects_invalid_dependencies(deployed, monkeypatch, change):
    from backend.services import chat_voice_acceptance as review
    client, maker = deployed
    req = await edit(client, {("wechat",side):"all" for side in SIDES})
    await post(client, "test", **req)
    if change == "model":
        async def changed(*args, **kwargs):
            return "different"
        monkeypatch.setattr(review, "prompt_revision", changed)
    elif change == "secret":
        monkeypatch.setenv("CHAT_VOICE_PLAYBACK_SECRET","short")
    elif change == "storage":
        def unavailable(env):
            raise StorageError("unavailable")
        monkeypatch.setattr(VoiceStorage, "configured", unavailable)
    elif change in ("asr","tts"):
        async with maker.begin() as db:
            pub = (await svc.state(db)).live
            await svc.record(db, svc.service_key(pub, "recording" if change=="asr" else "reply"), {}, "fixture")
    elif change == "revision":
        req = await edit(client, {("ios_chrome","reply"):"all"})
    else:
        cfg = (await client.get(API)).json()["data"]["draft"]
        cfg["asr_ref"] = "chat_asr"
        await post(client,"draft",config=cfg,**req)
        req["revision"] += 1
        await post(client,"test",**req)
    assert "manual_available" not in (await client.get(API)).json()["data"]
    await post(client,"manual-publish",20022,confirm="RELEASE V3",**req)
    assert (await cap.load_published("production", maker)).version == 2


def test_one_production_codec_slot_and_bounded_wait(monkeypatch):
    monkeypatch.setenv("CHAT_VOICE_ENV", "production")
    entered, finish = Event(), Event()
    def running(command, timeout):
        entered.set()
        assert finish.wait(2)
        return timeout
    monkeypatch.setattr(codec.subprocess, "run", running)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(codec.run, ["ffmpeg"], timeout=4)
        try:
            assert entered.wait(1)
            with pytest.raises(subprocess.TimeoutExpired):
                codec.run(["ffmpeg"], timeout=.02)
        finally:
            finish.set()
        assert 0 < first.result() <= 4
        assert 0 < codec.run(["ffmpeg"], timeout=2) <= 2
