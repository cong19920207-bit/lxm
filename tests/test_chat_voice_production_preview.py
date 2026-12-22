"""限时验收仅在隔离库运行，生产服务和音频存储使用替身。"""
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select

from backend.models import AdminConfig
from backend.routers import chat_voice
from backend.services import chat_voice_admin as admin, chat_voice_capabilities as cap
from backend.services import chat_voice_drafts as drafts, chat_voice_listening, chat_voice_synthesis
from tests.chat_voice_admin_support import provide_proofs
from tests.test_chat_voice_capabilities import CONTEXT, row
from tests.test_chat_voice_drafts import BODY
from tests.test_chat_voice_local_preview import capabilities, local

pytestmark = pytest.mark.asyncio
WINDOW = "CHAT_VOICE_ACCEPTANCE_WINDOW"
START = 1800000000


@pytest_asyncio.fixture
async def production(local, monkeypatch):
    monkeypatch.setenv("CHAT_VOICE_ENV", "production")
    monkeypatch.delenv("CHAT_VOICE_LOCAL_PREVIEW_USER_ID")
    monkeypatch.delenv("VOICE_ALLOW_INSECURE_LOCAL")
    monkeypatch.setenv(WINDOW, f"1:4:6:{START}")
    monkeypatch.setattr(cap, "time", lambda: START + 1, raising=False)
    async with local.begin() as db:
        db.add(row(cap.CONFIG_KEY, 4, dict(environment="production", asr_ref="doubao_s2s", tts_ref="doubao_s2s")))
    await provide_proofs(local, terminals=[])
    return local


async def test_acceptance_never_satisfies_formal_release(production):
    for ua in ("Chrome/131 Safari/537", "iPhone Version/18 Mobile Safari/604", "Android Chrome/129 Mobile"):
        grant = await capabilities(1, ua)
        assert grant["can_record"] and grant["can_reply"]
        other = await capabilities(2, ua)
        assert not other["can_record"] and not other["can_reply"]
    for ua in ("MicroMessenger/8 Chrome/131", "unknown"):
        closed = await capabilities(1, ua)
        assert not closed["can_record"] and not closed["can_reply"]
    async with production.begin() as db:
        panel = await admin.panel(db, True)
        assert panel["acceptance_window"]["account"] == 1
        assert panel["acceptance_window"]["expires_at"] == START + 86400
        assert (await admin.panel(db, False))["acceptance_window"]["account"] is None
        assert all(panel["readiness"][t][s] for t in admin.TERMINALS for s in admin.SIDES)
        assert not await db.scalar(select(AdminConfig.id).where(AdminConfig.config_key.like("chat_voice_terminal_%")))
        state = await admin.state(db)
        state.draft = cap.ChatVoiceConfig.model_validate_json(admin.encode(panel["current"] | {
            "terminals": {"desktop_chrome": {"reply": {"mode":"all"}, "recording": {"mode":"all"}}}}))
        assert len((await admin.inspect_draft(db, state))[1]) == 2


@pytest.mark.parametrize("value", ["", "*", "0:4:6:1800000000", "1,2:4:6:1800000000",
    "1:4:6:1800000002", "1:4:6:1799913601", "1:3:6:1800000000", "1:4:5:1800000000"])
async def test_invalid_expired_or_unbound(production, monkeypatch, value):
    monkeypatch.setenv(WINDOW, value)
    result = await capabilities(1)
    assert not result["can_record"] and not result["can_reply"]


async def test_limits_and_revoke(production, monkeypatch):
    async def sqlite_now(db):
        return datetime.utcnow()
    monkeypatch.setattr(chat_voice_listening, "db_now", sqlite_now)
    pub = await cap.load_published("production", production)
    async with production.begin() as db:
        proof = await admin.verification(db, pub, CONTEXT.terminal)
        initial = cap.decide(pub, CONTEXT, proof)
        assert initial.can_record and initial.can_reply and not initial.styles
        for change in (dict(asr=None), dict(tts=None), dict(voice=None), dict(standard_model=None),
                       dict(environment="local"), dict(terminal="wechat")):
            blocked = cap.decide(pub, CONTEXT, replace(proof, **change))
            assert not blocked.can_record and not blocked.can_reply
        for name in ("can_record", "mic_authorized", "notice_accepted", "h5_chat"):
            assert not cap.decide(pub, replace(CONTEXT, **{name:False}), proof).can_record
        for name in ("can_play", "time_available", "h5_chat"):
            assert not cap.decide(pub, replace(CONTEXT, **{name:False}), proof).can_reply
        body = chat_voice.Begin(**BODY)
        for uid, attempt in [(2, body), (1, body.model_copy(update={"pressed":False})),
                             (1, body.model_copy(update={"terminal":"wechat"}))]:
            with pytest.raises(drafts.DraftError):
                await drafts.create(db, uid, attempt, sessions=production)
        assert (await drafts.create(db, 1, body, sessions=production))["draft_id"]
        turn = SimpleNamespace(capability=initial, terminal=CONTEXT.terminal)
        attempt = SimpleNamespace(channel="h5", playback={"can_play":True,"terminal":CONTEXT.terminal})
        assert (await chat_voice_synthesis.current_capability(db, 1, turn, attempt)).can_reply
        monkeypatch.delenv(WINDOW)
        assert not (await chat_voice_synthesis.current_capability(db, 1, turn, attempt)).can_reply


@pytest.mark.parametrize("key,value", [("CHAT_VOICE_ENV","local"), ("VOICE_ALLOW_INSECURE_LOCAL","1"),
    ("CHAT_VOICE_LOCAL_PREVIEW_ALL","1"), ("CHAT_VOICE_PLAYBACK_SECRET","short"),
    ("DOUBAO_S2S_ACCESS_KEY","changed")])
async def test_production_preconditions(production, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    result = await capabilities(1)
    assert not result["can_record"] and not result["can_reply"]


async def test_mismatched_terminal_is_not_used(production):
    from fastapi import Response
    from backend.routers.chat import _playback
    request = SimpleNamespace(headers={"user-agent":"MicroMessenger/8 Chrome/131"})
    client = SimpleNamespace(terminal="desktop_chrome", model_dump=lambda: {"terminal":"desktop_chrome","can_play":True})
    req = SimpleNamespace(voice_capability=None, voice_client=client)
    assert _playback(req,request) == {}
    async with production.begin() as db:
        result = await chat_voice.create_draft(chat_voice.Begin(**BODY),request,Response(),1,db)
        assert result.code == 10110
    request.headers["user-agent"] = "Chrome/131 Safari/537"
    assert _playback(req, request) == {"playback":{"terminal":"desktop_chrome","can_play":True}}


async def test_storage_and_configuration_must_remain_valid(production, monkeypatch):
    from backend.services.chat_voice_storage import StorageError, VoiceStorage
    pub = await cap.load_published("production", production)
    async with production() as db:
        proof = await admin.verification(db, pub, CONTEXT.terminal)
    def unavailable(environment):
        raise StorageError("unavailable")
    monkeypatch.setattr(VoiceStorage, "configured", unavailable)
    flags = cap.decide(pub, CONTEXT, proof)
    assert not flags.can_record and not flags.can_reply
    assert cap.acceptance_window(replace(pub, version=5), proof) is None
    partial = pub.config.model_copy(update={"terminals":{"wechat":cap.TerminalScope(reply=cap.Scope(mode="all"))}})
    assert cap.acceptance_window(replace(pub,config=partial), proof) is None
