"""独立的豆包流式 ASR 2.0。只在收齐结束帧及最终包时交付文本。"""
import asyncio
from dataclasses import dataclass, field
from datetime import datetime
import gzip
import json
import math
import struct
from typing import AsyncIterable, Literal
from uuid import uuid4

import websockets

from backend.config import get_chat_voice_credentials
from backend.services.chat_voice_capabilities import ASR_RESOURCE, Resource, resource_identity

ENDPOINT = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream"
PACKET_BYTES = 6400  # 16 kHz 单声道 16 bit，200 ms
FINAL_SECONDS = 10
EMOTIONS = {"happy", "sad", "angry", "neutral", "surprise"}


@dataclass(frozen=True)
class End:
    # 由采集层记录松手或正常录满的单调时钟，不能在重试时重新起算。
    released_at: float | None = None
    reason: Literal["complete", "cancelled", "abandoned"] = "complete"


@dataclass(frozen=True)
class Cue:
    index: int
    start_ms: int
    end_ms: int
    emotion: str | None
    speech_rate: float | None
    volume: float | None
    confidence: float | None


@dataclass(frozen=True)
class Usage:
    call_id: str
    draft_ref: str
    testing: bool
    started_at: datetime
    outcome: str
    duration_ms: int | None
    unit: str = "ms"

    @property
    def measured(self):
        return self.duration_ms is not None


@dataclass
class Recognition:
    usage: Usage
    text: str | None = field(default=None, repr=False)
    cues: tuple[Cue, ...] = field(default=(), repr=False)
    provider_code: int | None = None
    final_received: bool = False

    def clear_cues(self):
        self.cues = ()


class _Stop(Exception):
    def __init__(self, status, code=None):
        super().__init__(status)
        self.status, self.code = status, code


def _frame(sequence: int, body: bytes, *, init=False):
    data = gzip.compress(body)
    head = bytes((0x11, 0x11 if init else (0x23 if sequence < 0 else 0x21),
                  0x11 if init else 0x01, 0))
    return head + struct.pack(">iI", sequence, len(data)) + data


def _decode(raw):
    if not isinstance(raw, bytes) or len(raw) < 8 or raw[0] >> 4 != 1:
        raise _Stop("invalid_packet")
    offset = (raw[0] & 15) * 4
    kind, flags = raw[1] >> 4, raw[1] & 15
    if kind == 15:
        code, = struct.unpack_from(">I", raw, offset)
        raise _Stop("provider_error", code)
    if kind != 9 or offset < 4 or flags not in (0, 1, 2, 3):
        raise _Stop("invalid_packet")
    if flags & 1:
        # 客户端尾包使用负序号。服务端响应按结束位判定，不能假定序号也为负。
        offset += 4
    size, = struct.unpack_from(">I", raw, offset)
    body = raw[offset+4:]
    if len(body) != size:
        raise _Stop("incomplete_packet")
    if raw[2] & 15 == 1:
        body = gzip.decompress(body)
    packet = json.loads(body)
    if not isinstance(packet, dict):
        raise _Stop("invalid_packet")
    if packet.get("code") not in (None, 0, 20000000):
        raise _Stop("provider_error", _integer(packet.get("code")))
    return bool(flags & 2), packet


def _integer(value):
    return value if type(value) is int and value >= 0 else None


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _cue(index, utterance):
    start, end = (_integer(utterance.get(k)) for k in ("start_time", "end_time"))
    if start is None or end is None or end <= start:
        return None
    extra = utterance.get("additions")
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except ValueError:
            extra = None
    if not isinstance(extra, dict):
        extra = {}
    emotion = extra.get("emotion")
    if not isinstance(emotion, str) or emotion not in EMOTIONS:
        emotion = None
    return Cue(index, start, end, emotion, _number(extra.get("speech_rate")),
               _number(extra.get("volume")), _number(utterance.get("confidence")))


def _final(packet):
    # result_type=full，绝不把先前分句叠加到最终全文上。
    results = packet.get("result") or []
    if isinstance(results, dict):
        results = [results]
    texts, cues, seen = [], [], set()
    for result in results:
        if result.get("reliable") is False or result.get("low_confidence") is True:
            raise _Stop("unreliable")
        text = result.get("text")
        if not isinstance(text, str) or not text.strip():
            raise _Stop("no_speech")
        texts.append(text)
        for i, utterance in enumerate(result.get("utterances") or []):
            if not isinstance(utterance, dict) or utterance.get("definite") is False:
                continue
            cue = _cue(i, utterance)
            if cue and (cue.start_ms, cue.end_ms) not in seen:
                seen.add((cue.start_ms, cue.end_ms))
                cues.append(cue)
    text = "".join(texts).strip()
    if not text:
        raise _Stop("no_speech")
    if len(text) > 2000:
        raise _Stop("too_long")
    return text, tuple(cues)


class StreamingASR:
    def __init__(self, resource: Resource, *, connect=websockets.connect):
        self.resource, self.connect = resource, connect

    async def recognize(self, frames: AsyncIterable[bytes | End], draft_ref: str, *,
                        testing: bool, record_usage) -> Recognition:
        """每次真实调用只回传一次计量。记录方按 call_id 保存，独立于暂存音频。"""
        res = self.resource
        if (not res or res.name != ASR_RESOURCE or res.reference not in ("chat_asr", "doubao_s2s")
                or res != resource_identity(res.environment, res.name, res.reference)):
            raise ValueError("asr_not_configured")
        app_id, access = get_chat_voice_credentials(res.reference)
        call_id, started = str(uuid4()), datetime.utcnow()
        headers = {"X-Api-App-Key": app_id, "X-Api-Access-Key": access,
                   "X-Api-Resource-Id": res.name, "X-Api-Request-Id": call_id,
                   "X-Api-Connect-Id": call_id}
        init = {"user": {"uid": call_id},
                "audio": {"format": "pcm", "codec": "raw", "bits": 16, "rate": 16000, "channel": 1},
                "request": {"model_name": "bigmodel", "result_type": "full", "show_utterances": True,
                            "enable_emotion_detection": True, "show_speech_rate": True, "show_volume": True}}
        duration = code = text = None
        cues = ()
        outcome, final = "interrupted", False
        loop = asyncio.get_running_loop()
        tail_sent = False

        async def receive(ws):
            nonlocal duration, final
            while True:
                last, packet = _decode(await ws.recv())
                observed = _integer((packet.get("audio_info") or {}).get("duration"))
                if observed is not None:
                    # 供应商回传累计识别时长。重复回执不能相加。
                    duration = observed
                if last:
                    if not tail_sent:
                        raise _Stop("missing_tail")
                    final = True
                    return _final(packet)

        async def send(ws, waiting):
            nonlocal tail_sent
            buffer = bytearray()
            seq = 2
            async for item in frames:
                if isinstance(item, End):
                    if item.reason in ("cancelled", "abandoned"):
                        raise _Stop(item.reason)
                    if item.reason != "complete" or not buffer or len(buffer) % 2:
                        raise _Stop("missing_tail")
                    released = item.released_at if item.released_at is not None else loop.time()
                    deadline = min(released, loop.time()) + FINAL_SECONDS
                    if deadline <= loop.time():
                        raise _Stop("timeout")
                    async with asyncio.timeout_at(deadline):
                        tail_sent = True
                        await ws.send(_frame(-seq, bytes(buffer)))
                        return await waiting
                if not isinstance(item, bytes) or len(item) % 2:
                    raise _Stop("incomplete_packet")
                buffer.extend(item)
                while len(buffer) > PACKET_BYTES:
                    await ws.send(_frame(seq, bytes(buffer[:PACKET_BYTES])))
                    del buffer[:PACKET_BYTES]
                    seq += 1
            raise _Stop("missing_tail")

        try:
            async with self.connect(ENDPOINT, additional_headers=headers, max_size=2**20,
                                    open_timeout=5, close_timeout=1, compression=None) as ws:
                async with asyncio.timeout(5):
                    await ws.send(_frame(1, json.dumps(init).encode(), init=True))
                    last, _ = _decode(await ws.recv())
                    if last:
                        raise _Stop("missing_tail")
                waiting = asyncio.create_task(receive(ws))
                sending = asyncio.create_task(send(ws, waiting))
                try:
                    done, _ = await asyncio.wait((sending, waiting), return_when=asyncio.FIRST_COMPLETED)
                    if waiting in done and not tail_sent:
                        await waiting
                    text, cues = await sending
                    outcome = "success"
                finally:
                    waiting.cancel()
                    sending.cancel()
                    await asyncio.gather(waiting, sending, return_exceptions=True)
        except _Stop as exc:
            outcome, code = exc.status, exc.code
        except TimeoutError:
            outcome = "timeout"
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        except Exception as exc:
            # 不回显供应商报错正文、帧、请求头或异常堆栈。
            code = _integer(getattr(getattr(exc, "response", None), "status_code", None))
            outcome = "provider_error" if code else "interrupted"
        finally:
            usage = Usage(call_id, draft_ref, testing, started, outcome, duration)
            await record_usage(usage)
        if outcome != "success":
            text, cues = None, ()
        return Recognition(usage, text, cues, code, final)
