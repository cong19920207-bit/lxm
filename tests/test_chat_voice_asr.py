"""B03、C17、C20。协议桩不使用真实音频和真实凭据。"""
import asyncio
import gzip
import json
import struct
from unittest.mock import AsyncMock

import pytest

from backend.services.chat_voice_asr import End, StreamingASR
from backend.services.chat_voice_capabilities import ASR_RESOURCE, resource_identity

pytestmark = pytest.mark.asyncio


def response(packet, last=False):
    raw = gzip.compress(json.dumps(packet).encode())
    return (bytes([0x11, 0x93 if last else 0x91, 0x11, 0]) +
            struct.pack(">iI", -3 if last else 1, len(raw)) + raw)


class Wire:
    def __init__(self, result, duration=400):
        self.inbox = asyncio.Queue()
        self.inbox.put_nowait(response({}))
        self.result, self.duration = result, duration
        self.audio, self.headers = [], None

    def __call__(self, url, **kwargs):
        assert url.endswith("/sauc/bigmodel_nostream")
        self.headers = kwargs["additional_headers"]
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def recv(self):
        return await self.inbox.get()

    async def send(self, frame):
        seq, size = struct.unpack(">iI", frame[4:12])
        assert len(frame) == size + 12
        data = gzip.decompress(frame[12:])
        if seq == 1:
            self.init = json.loads(data)
            return
        self.audio.append((seq,data))
        packet = {"result":{"text":"不能交付的半句"}}
        if self.duration is not None:
            packet["audio_info"] = {"duration":self.duration}
        for _ in range(2):
            await self.inbox.put(response(packet))
        if seq < 0 and self.result is not None:
            await self.inbox.put(response({**packet, "result":self.result}, last=True))


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.setenv("DOUBAO_CHAT_ASR_APP_ID", "synthetic")
    monkeypatch.setenv("DOUBAO_CHAT_ASR_ACCESS_KEY", "private-test-key")
    res = resource_identity("test", ASR_RESOURCE, "chat_asr")
    return lambda wire: StreamingASR(res, connect=wire)


async def stream(end=End()):
    for _ in range(14):
        yield b"12"*500
    await asyncio.sleep(0)
    if end:
        yield end


async def test_final_only_and_ordered_tone_reversal(adapter, caplog):
    emotions = ["happy", "sad", "angry", "neutral", "surprise", "unrecognized", None]
    utterances = [{"start_time":i*50, "end_time":i*50+45, "definite":True,
                   "additions":{"emotion":emotion, "speech_rate":"2.5","volume":-20}}
                  for i,emotion in enumerate(emotions)]
    utterances[-1].pop("additions")
    wire = Wire({"text":"测试最终稿，短尾句。", "utterances":utterances+[utterances[0]]})
    sink = AsyncMock()
    result = await adapter(wire).recognize(stream(), "d", testing=True, record_usage=sink)
    assert result.text == "测试最终稿，短尾句。" and result.final_received
    assert [c.emotion for c in result.cues] == emotions[:5]+[None,None]
    assert all(c.confidence is None for c in result.cues)
    assert result.cues[1].speech_rate == 2.5 and result.cues[1].volume == -20
    assert result.cues[-1].speech_rate is None and result.cues[-1].volume is None
    assert [s for s,_ in wire.audio] == [2,3,-4]
    assert [len(data) for _,data in wire.audio] == [6400,6400,1200]
    assert b"".join(data for _,data in wire.audio) == b"12"*7000
    assert wire.init["audio"]["rate"] == 16000
    for field in ("show_utterances", "enable_emotion_detection", "show_speech_rate", "show_volume"):
        assert wire.init["request"][field] is True
    assert wire.headers["X-Api-Resource-Id"] == "volc.seedasr.sauc.duration"
    assert result.usage.call_id == wire.headers["X-Api-Request-Id"]
    sink.assert_awaited_once_with(result.usage)
    assert result.usage.duration_ms == 400 and result.usage.testing
    assert "测试最终稿" not in repr(result) + caplog.text
    result.clear_cues()
    assert not result.cues


@pytest.mark.parametrize("packet,end,status", [
    ({"text":""}, End(), "no_speech"),
    ({"text":"低可信", "reliable":False}, End(), "unreliable"),
    ({"text":"测"*2001}, End(), "too_long"),
    ({"text":"半句"}, None, "missing_tail"),
    (None, End(reason="cancelled"), "cancelled"),
    (None, End(reason="abandoned"), "abandoned"),
])
async def test_no_partial_results(adapter, packet, end, status):
    wire, sink = Wire(packet), AsyncMock()
    result = await adapter(wire).recognize(stream(end), "d1", testing=False, record_usage=sink)
    assert result.usage.outcome == status and not result.text and not result.cues
    sink.assert_awaited_once_with(result.usage)
    assert result.usage.draft_ref == "d1" and not result.usage.testing
    assert result.usage.duration_ms == 400


async def test_timeout_measured_from_release_and_missing_usage(adapter):
    sink = AsyncMock()
    loop = asyncio.get_running_loop()
    end = End(loop.time()-9.95)
    async with asyncio.timeout(1):
        result = await adapter(Wire(None, None)).recognize(stream(end), "d2", testing=True, record_usage=sink)
    assert result.usage.outcome == "timeout" and result.text is None
    assert not result.usage.measured and result.usage.duration_ms is None
    assert loop.time() >= end.released_at+10
    sink.assert_awaited_once()


async def test_interrupted_after_partial(adapter):
    async def interrupted():
        yield b"12"*8000
        await asyncio.sleep(0)
        raise ConnectionError("synthetic")
    result = await adapter(Wire(None)).recognize(interrupted(), "d", testing=True, record_usage=AsyncMock())
    assert result.usage.outcome == "interrupted" and not result.text


async def test_server_final_flag_with_positive_response_sequence(adapter):
    class PositiveSequence(Wire):
        async def recv(self):
            raw = await super().recv()
            if raw[1] == 0x93:
                return raw[:4] + struct.pack(">i", 4) + raw[8:]
            return raw

    result = await adapter(PositiveSequence({"text":"完整尾句"})).recognize(
        stream(), "d", testing=True, record_usage=AsyncMock())
    assert result.final_received and result.text == "完整尾句"
