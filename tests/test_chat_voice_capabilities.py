"""A01、N23 的能力层断言。验证结果为受控输入，不代表目标环境可用。"""
from dataclasses import replace
from hashlib import sha256
import json

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.constants.realtime_voice_config import VOICE_CALL_CONFIG_KEY, get_default_voice_call_config
from backend.models import AdminConfig
from backend.services.chat_voice_capabilities import (
    CONFIG_KEY, STANDARD, EXPRESSIVE, MAPPING_VERSION, ChatContext, ChatVoiceConfig, Published,
    Verification, VoiceSnapshot, decide, load_published,
)
from tests.chat_voice_support import isolated_db

CONTEXT = ChatContext(1, "desktop_chrome", True, True, True, True, True)
PERSONA = '{"name":"test"}'
PERSONA_HASH = "sha256:" + sha256(PERSONA.encode()).hexdigest()


def config(recording=True, reply=True):
    access = {"mode": "accounts", "accounts": [1]}
    return {"environment": "test", "enhancements": ["sleepy", "happy"],
            "terminals": {t: {"recording": access if recording else {},
                              "reply": {"mode": "all"} if reply else {}}
                          for t in ("iphone_safari", "ios_chrome", "android_chrome", "wechat", "desktop_chrome")}}


def row(key, version, value, draft=False):
    return AdminConfig(config_key=key, version=version, is_draft=draft,
                       is_active=True, config_value=json.dumps(value) if isinstance(value, dict) else value)


@pytest.fixture
def credentials(monkeypatch):
    for k in ("ASR", "TTS"):
        monkeypatch.setenv("DOUBAO_CHAT_"+k+"_APP_ID", "test")
        monkeypatch.setenv("DOUBAO_CHAT_"+k+"_ACCESS_KEY", "test-credential")


@pytest_asyncio.fixture
async def sessions(monkeypatch, credentials):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    async with isolated_db() as engine:
        async with engine.begin() as conn:
            await conn.run_sync(AdminConfig.__table__.create)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        voice = get_default_voice_call_config(dict(config_key="persona", version=2, content_sha256=PERSONA_HASH))
        voice["voice"].update(voice_id="S_synthetic", voice_version="test", speech_rate=10)
        async with maker.begin() as db:
            db.add_all([row("persona", 2, PERSONA), row(VOICE_CALL_CONFIG_KEY, 6, voice),
                        row(VOICE_CALL_CONFIG_KEY, 7, {}, True), row(CONFIG_KEY, 4, config(False, False), True)])
        yield maker


def verified(pub, terminal="desktop_chrome"):
    return Verification("test", terminal, True, True, True, pub.asr, pub.tts, pub.voice,
                        STANDARD, EXPRESSIVE, MAPPING_VERSION, frozenset({"happy", "cute"}))


@pytest.mark.parametrize("recording,reply", [(True,False), (False,True), (True,True), (False,False)])
@pytest.mark.parametrize("terminal", ["iphone_safari", "ios_chrome", "android_chrome", "wechat", "desktop_chrome"])
def test_directions(terminal, recording, reply, credentials):
    voice = VoiceSnapshot(3, 2, PERSONA_HASH, "S_synthetic", "test", 10, 0, False)
    pub = Published(2, ChatVoiceConfig.model_validate_json(json.dumps(config(recording, reply))), voice)
    cap = decide(pub, replace(CONTEXT, terminal=terminal), verified(pub, terminal))
    assert (cap.can_record, cap.can_reply) == (recording, reply)
    assert cap.recording_reason == (None if recording else "recording_closed")
    assert cap.reply_reason == (None if reply else "reply_closed")
    assert cap.voice == (voice if reply else None)
    assert cap.styles == ({"happy"} if reply else set())


@pytest.mark.asyncio
async def test_publication_and_revocation(sessions):
    closed = await load_published("test", sessions)
    assert closed.version == 0 and closed.config.terminals == {}
    async with sessions.begin() as db:
        db.add(row(CONFIG_KEY, 5, config()))
    pub = await load_published("test", sessions)
    assert pub.version == 5
    assert pub.voice == VoiceSnapshot(6, 2, PERSONA_HASH, "S_synthetic", "test", 10, 0, False)
    proof = verified(pub)
    assert decide(pub, CONTEXT, proof).can_reply
    assert (await load_published("production", sessions)).version == 0
    async with sessions.begin() as db:
        current = await db.scalar(select(AdminConfig).filter_by(config_key=CONFIG_KEY, version=5))
        current.is_active = False
        db.add(row(CONFIG_KEY, 6, config(True, False)))
    cap = decide(await load_published("test", sessions), CONTEXT, proof)
    assert cap.can_record and not cap.can_reply and cap.voice is None
    async with sessions() as db:
        assert (await db.scalar(select(AdminConfig).filter_by(config_key=VOICE_CALL_CONFIG_KEY, version=6))).is_active


@pytest.mark.asyncio
async def test_independent_proofs_and_identity(sessions, monkeypatch):
    async with sessions.begin() as db:
        db.add(row(CONFIG_KEY, 5, config()))
    pub = await load_published("test", sessions)
    proof = verified(pub)
    for changes, reason in [
        ({"private_recording":False}, "private_storage_unavailable"), ({"asr":None}, "asr_unverified"),
        ({"input_passed":False}, "input_unverified"),
    ]:
        result = decide(pub, CONTEXT, replace(proof, **changes))
        assert result.recording_reason == reason and result.can_reply
    for changes in (dict(mic_authorized=False), dict(can_record=False), dict(notice_accepted=False), dict(user_id=2)):
        result = decide(pub, replace(CONTEXT, **changes), proof)
        assert not result.can_record and result.can_reply
    for changes in (dict(voice=None), dict(standard_model=None), dict(tts=None),
                    dict(voice=replace(pub.voice, config_version=5)), dict(output_passed=False)):
        result = decide(pub, CONTEXT, replace(proof, **changes))
        assert result.can_record and not result.can_reply and result.voice is None
    for changes in (dict(can_play=False), dict(time_available=False)):
        result = decide(pub, replace(CONTEXT, **changes), proof)
        assert result.can_record and not result.can_reply
    for changes in (dict(user_id=None), dict(h5_chat=False), dict(terminal="wechat")):
        result = decide(pub, replace(CONTEXT, **changes), proof)
        assert not result.can_record and not result.can_reply
    monkeypatch.setenv("DOUBAO_CHAT_TTS_ACCESS_KEY", "rotated")
    assert decide(pub, CONTEXT, proof).reply_reason == "tts_unverified"


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["invalid", "missing", "persona", "duplicate"])
async def test_no_voice_fallback(sessions, case):
    async with sessions.begin() as db:
        db.add(row(CONFIG_KEY, 5, config()))
        active = await db.scalar(select(AdminConfig).filter_by(config_key=VOICE_CALL_CONFIG_KEY, version=6))
        if case == "invalid":
            active.config_value = "{}"
        if case == "missing":
            active.is_active = False
        if case == "persona":
            (await db.scalar(select(AdminConfig).filter_by(config_key="persona"))).config_value = "mismatch"
        if case == "duplicate":
            db.add(row(VOICE_CALL_CONFIG_KEY, 8, active.config_value))
    pub = await load_published("test", sessions)
    assert pub.voice is None
    cap = decide(pub, CONTEXT, verified(pub))
    assert cap.can_record and cap.reply_reason == "voice_unverified"


@pytest.mark.parametrize("change", [{"asr_ref":"arbitrary"}, {"tts_resource":"other"},
                                    {"url":"https://invalid"}, {"enhancements":["unknown"]},
                                    {"terminals":{"wechat":{"reply":{"mode":"accounts","accounts":[]}}}},
                                    {"terminals":{"wechat":{"reply":{"mode":"accounts","accounts":[1,1]}}}}])
def test_invalid_config_rejected(change):
    with pytest.raises(ValueError):
        ChatVoiceConfig.model_validate_json(json.dumps({**config(), **change}))
