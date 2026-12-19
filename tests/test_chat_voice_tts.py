"""C12、C13、C19。桩响应和真实 MP3 解码，不调用外部接口。"""
import base64
from dataclasses import replace
import json
import os
import shutil
import subprocess

import httpx
import pytest

from backend.services.chat_voice_capabilities import (
    ChatVoiceConfig, Published, VoiceSnapshot, decide, STANDARD, EXPRESSIVE,
)
from backend.services.chat_voice_tts import ChatTTS, DIRECTIONS
from tests.test_chat_voice_capabilities import config, credentials, verified, CONTEXT, PERSONA_HASH

pytestmark = pytest.mark.asyncio


@pytest.fixture
def published(credentials):
    value = config()
    value["enhancements"] = ["gentle", "comforting", "happy", "playful", "cute", "shy", "sleepy"]
    return Published(5, ChatVoiceConfig.model_validate_json(json.dumps(value)),
                     VoiceSnapshot(6, 2, PERSONA_HASH, "S_synthetic", "v1", 10, 0, False))


@pytest.fixture
def cap(published):
    return decide(published, CONTEXT, replace(verified(published), styles=frozenset(DIRECTIONS)))


def fixture_audio(source):
    binary = os.getenv("CHAT_VOICE_FFMPEG", "ffmpeg")
    if not shutil.which(binary):
        pytest.skip("真实解码用例需要项目镜像中的 ffmpeg")
    return subprocess.check_output([binary, "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                                    source, "-t", "0.3", "-ar", "24000", "-ac", "1", "-f", "mp3", "pipe:1"])


def complete(data):
    packets = [{"code":0, "data":base64.b64encode(b).decode()} for b in (data[:25], data[25:])]
    packets.append({"code":20000000, "usage":{"text_words":16}})
    return httpx.Response(200, content="".join(json.dumps(x) for x in packets))


class Capture:
    def __init__(self, response):
        self.requests = []
        self.response = response
        self.api = ChatTTS(transport=httpx.MockTransport(self.send))

    def send(self, request):
        assert str(request.url) == "https://openspeech.bytedance.com/api/v3/tts/unidirectional"
        assert request.headers["X-Api-Resource-Id"] == "seed-icl-2.0"
        assert request.headers["X-Control-Require-Usage-Tokens-Return"] == "*"
        self.requests.append(json.loads(request.content)["req_params"])
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


@pytest.mark.parametrize("style", ["gentle","comforting","happy","playful","cute","shy","sleepy"])
async def test_approved_styles(cap, style, caplog):
    wire = Capture(httpx.Response(403))
    result = await wire.api.synthesize(cap, "最终稿", style, timeout=1)
    params, = wire.requests
    assert result.target_style == style and result.model == "seed-tts-2.0-expressive"
    assert params["text"] == "最终稿" and params["speaker"] == "S_synthetic"
    assert params["audio_params"] == {"format":"mp3","sample_rate":24000,"speech_rate":10,"loudness_rate":0}
    instruction, = json.loads(params["additions"])["context_texts"]
    assert instruction and "最终稿" not in instruction
    assert result.outcome == "authorization_failed"
    assert "最终稿" not in caplog.text and "private-test-key" not in caplog.text


@pytest.mark.parametrize("style,conflict", [(None,False), ("natural",False), ("unknown",False), ("happy",True)])
async def test_natural(cap, style, conflict):
    wire = Capture(httpx.Response(403))
    result = await wire.api.synthesize(cap, "字句", style, conflict=conflict, timeout=1)
    params, = wire.requests
    assert result.target_style == "natural"
    assert params["model"] == "seed-tts-2.0-standard" and "additions" not in params


@pytest.mark.parametrize("change", [dict(styles=frozenset()), dict(expressive_model=None),
                                    dict(expressive_model="new-model"), dict(mapping_version="v2")])
async def test_stale_enhancement_goes_direct_to_standard(published, change):
    cap = decide(published, CONTEXT, replace(verified(published), **change))
    wire = Capture(httpx.Response(403))
    result = await wire.api.synthesize(cap, "晚安", "happy", timeout=1)
    params, = wire.requests
    assert result.target_style == "happy" and result.model == STANDARD
    assert "additions" not in params and params["text"] == "晚安"


async def test_no_baseline_or_revoked_credential_no_request(published, cap, monkeypatch):
    wire = Capture(httpx.Response(403))
    blocked = decide(published, CONTEXT, replace(verified(published), standard_model=None))
    with pytest.raises(ValueError):
        await wire.api.synthesize(blocked, "你好", timeout=1)
    monkeypatch.delenv("DOUBAO_CHAT_TTS_ACCESS_KEY")
    with pytest.raises(ValueError):
        await wire.api.synthesize(cap, "你好", timeout=1)
    assert not wire.requests


@pytest.mark.parametrize("message,outcome", [
    ("[Invalid argument] InvalidModel","enhancement_unavailable"),
    ("unsupported style","style_unsupported"),
    ("speaker permission denied: access denied","authorization_failed"),
    ("sensitive content","safety_rejected"), ("unrecognized","provider_error"),
])
@pytest.mark.parametrize("http_status", [200,400])
async def test_error_classification(cap, message, outcome, http_status):
    wire = Capture(httpx.Response(http_status, json={"code":45000000, "message":message}))
    result = await wire.api.synthesize(cap, "测试", "comforting", timeout=1)
    assert result.outcome == outcome and not result.audio and result.ended
    assert result.billed_chars is None and len(wire.requests) == 1


async def test_unfinished_is_never_delivered(cap):
    for response, expected in [(httpx.Response(200,json={"code":0,"data":"YWJj"}),"missing_end"),
                               (httpx.ReadTimeout("unknown"),"timeout_unknown")]:
        wire = Capture(response)
        result = await wire.api.synthesize(cap, "测试", "sleepy", timeout=1)
        assert result.outcome == expected and result.audio is None and not result.ended
        assert len(wire.requests) == 1


async def test_completed_audio_classification(cap):
    tone, silence = fixture_audio("sine=f=440"), fixture_audio("anullsrc")
    for data, expected in [(tone,"success"), (silence,"silent"), (b"bad","undecodable"), (b"","incomplete_audio")]:
        wire = Capture(complete(data))
        result = await wire.api.synthesize(cap, "测试", "sleepy", timeout=2)
        assert result.outcome == expected and result.billed_chars == 16 and result.model == EXPRESSIVE
        assert result.ended and len(wire.requests) == 1
        assert result.audio == (tone if expected == "success" else None)
        if expected == "success":
            assert 300 <= result.duration_ms < 500
